import json
from datetime import datetime, timezone
from pathlib import Path
from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    jsonify,
    send_file,
    abort,
    current_app,
)
from app.models.prescription import Prescription
from app.models.medicine import Medicine
from app.models.profile import Profile
from app.models.v2_models import (
    Document,
    ExtractionRun,
    MedicationOrder,
    AllergyRecord,
    SafetyAlert,
    VerificationEvent,
)
from app.extensions import db
from app.utils.file_handler import save_uploaded_file, get_safe_file_path
from app.utils.security import login_required, rate_limit, record_audit
from app.services.ai.prescription_analyzer import analyze_complete_prescription
from app.services.medication.schedule_service import save_schedules_for_prescription
from app.services.medication.comparison_service import compare_prescriptions
from app.services.notifications.notification_service import create_notification
from app.schemas.prescription_schema import serialize_prescription
from app.utils.logger import get_logger

logger = get_logger()
prescription_bp = Blueprint("prescriptions", __name__, url_prefix="/prescriptions")


def persist_analyzed_document(
    file_meta: dict,
    user_id: int,
    profile: Profile,
    document_type: str = "outpatient_prescription",
    facility_name: str = None,
) -> Prescription:
    """
    Shared pipeline used by both single-document upload and multi-document discharge reconciliation:
    - Saves Prescription & Document records
    - Executes extraction + ABDM normalization + MedGuard screening
    - Stores immutable ExtractionRun, MedicationOrder, and SafetyAlert rows
    - NEVER auto-generates active medication schedules before human verification.
    """
    structured_allergies = [
        a.to_dict() for a in AllergyRecord.query.filter_by(user_id=user_id, profile_id=profile.id).all()
    ]

    previous_prescription = Prescription.query.filter(
        Prescription.user_id == user_id,
        Prescription.profile_id == profile.id,
        Prescription.status == "completed"
    ).order_by(Prescription.created_at.desc()).first()

    prescription = Prescription(
        user_id=user_id,
        profile_id=profile.id,
        original_filename=file_meta["original_filename"],
        stored_filename=file_meta["stored_filename"],
        file_type=file_meta["file_type"],
        file_size=file_meta["file_size"],
        document_type=document_type or "outpatient_prescription",
        facility_name=(facility_name or "").strip() or None,
        verification_gate_status="pending_verification",
        status="processing",
    )
    db.session.add(prescription)
    db.session.commit()

    analysis = analyze_complete_prescription(
        file_path=file_meta["stored_path"],
        file_type=file_meta["file_type"],
        user_id=user_id,
        profile_data=profile.to_dict(),
        structured_allergies=structured_allergies,
    )

    structured = analysis["structured_data"]
    inferred_doc_type = document_type or structured.get("document_type") or "outpatient_prescription"
    resolved_facility = (facility_name or "").strip() or structured.get("facility_name")

    prescription.patient_name = structured.get("patient_name") or profile.name
    prescription.doctor_name = structured.get("doctor_name")
    prescription.document_type = inferred_doc_type
    prescription.facility_name = resolved_facility

    raw_date = structured.get("prescription_date")
    parsed_p_date = None
    if raw_date:
        from datetime import datetime as dt, date as dt_date
        if isinstance(raw_date, dt_date):
            parsed_p_date = raw_date
        elif isinstance(raw_date, dt):
            parsed_p_date = raw_date.date()
        elif isinstance(raw_date, str) and raw_date.strip():
            for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y", "%Y/%m/%d"):
                try:
                    parsed_p_date = dt.strptime(raw_date.strip(), fmt).date()
                    break
                except ValueError:
                    pass
    prescription.prescription_date = parsed_p_date.isoformat() if parsed_p_date else (str(raw_date).strip() if raw_date else None)
    prescription.page_count = analysis.get("page_count", 1)
    prescription.ocr_quality = analysis.get("ocr_quality", "fair")
    prescription.raw_ocr_text = analysis.get("raw_ocr_text", "")
    prescription.gemini_raw_response = analysis.get("gemini_raw_response", "")
    prescription.general_instructions = structured.get("general_instructions", [])
    prescription.unclear_items = structured.get("unclear_items", [])
    prescription.has_unclear_fields = True  # Pending human verification until confirmed
    prescription.clinical_safety = analysis.get("clinical_safety", {})
    prescription.status = "completed"

    # Persist Document & immutable ExtractionRun records
    doc = Document(
        user_id=user_id,
        profile_id=profile.id,
        prescription_id=prescription.id,
        document_type=inferred_doc_type,
        facility_name=resolved_facility,
        clinician_name=prescription.doctor_name,
        document_date=prescription.prescription_date,
        original_filename=prescription.original_filename,
        stored_filename=prescription.stored_filename,
        file_type=prescription.file_type,
        page_count=prescription.page_count,
    )
    db.session.add(doc)
    db.session.flush()

    ext_run = ExtractionRun(
        prescription_id=prescription.id,
        document_id=doc.id,
        ocr_engine="tesseract-ocr",
        vlm_model=analysis.get("vlm_model", "gemini-3-flash-preview"),
        ocr_quality=prescription.ocr_quality,
        raw_ocr_text=prescription.raw_ocr_text,
        raw_vlm_output=prescription.gemini_raw_response,
        parsed_payload_json=json.dumps(structured, default=str),
        status="completed",
        latency_ms=analysis.get("latency_ms"),
    )
    db.session.add(ext_run)

    # Persist extracted Medicines (zero invented defaults; human review pending)
    for med_data in structured.get("medicines", []):
        medicine = Medicine(
            prescription_id=prescription.id,
            profile_id=profile.id,
            name=med_data.get("name") or "Unclear Medicine",
            generic_name=med_data.get("generic_name"),
            brand_name=med_data.get("brand_name"),
            abdm_drug_code=med_data.get("abdm_drug_code"),
            normalized_ingredients=med_data.get("normalized_ingredients"),
            strength=med_data.get("strength"),
            form=med_data.get("form"),
            dosage=med_data.get("dosage"),
            frequency=med_data.get("frequency"),
            morning=med_data.get("morning"),
            afternoon=med_data.get("afternoon"),
            evening=med_data.get("evening"),
            night=med_data.get("night"),
            duration_days=med_data.get("duration_days"),
            food_instruction=med_data.get("food_instruction"),
            special_instruction=med_data.get("special_instruction"),
            raw_source_line=med_data.get("raw_source_line"),
            is_explicitly_discontinued=bool(med_data.get("is_explicitly_discontinued", False)),
            quantity=med_data.get("quantity"),
            confidence=med_data.get("confidence", 0.0),
            confidence_breakdown=med_data.get("confidence_breakdown"),
            why_taking_this=med_data.get("why_taking_this"),
            external_intelligence=med_data.get("external_intelligence"),
            dietary_guidelines=med_data.get("dietary_guidelines"),
            estimated_price=med_data.get("estimated_price"),
            verification_status=med_data.get("verification_status", "review_required"),
            ocr_agreement_status=med_data.get("ocr_agreement_status", "pending"),
            human_verification_status="pending_review",
            ocr_extracted_text=med_data.get("ocr_extracted_text"),
            gemini_extracted_text=med_data.get("gemini_extracted_text"),
            conflict_details=med_data.get("conflict_details"),
            source_page=med_data.get("source_page", 1),
            is_user_verified=False,
            schedule_blocked_reason="Awaiting human verification confirmation.",
        )
        db.session.add(medicine)
        db.session.flush()

        med_order = MedicationOrder(
            document_id=doc.id,
            prescription_id=prescription.id,
            medicine_id=medicine.id,
            source_page=medicine.source_page,
            raw_source_text=medicine.raw_source_line or medicine.gemini_extracted_text,
            extracted_brand_name=medicine.name,
            normalized_generic_name=medicine.generic_name,
            normalized_ingredients_json=medicine.normalized_ingredients_json,
            abdm_drug_code=medicine.abdm_drug_code,
            strength=medicine.strength,
            dosage_form=medicine.form,
            dose_quantity=medicine.dosage,
            frequency_text=medicine.frequency,
            duration_days=medicine.duration_days,
            food_instruction=medicine.food_instruction,
            is_explicitly_discontinued=medicine.is_explicitly_discontinued,
            discontinuation_note=medicine.special_instruction if medicine.is_explicitly_discontinued else None,
            per_field_confidence_json=medicine.confidence_breakdown_json,
            ocr_agreement_status=medicine.ocr_agreement_status,
            human_verification_status="pending_review",
            schedule_eligible=False,
        )
        db.session.add(med_order)

    db.session.commit()

    # Run MedGuard-backed reconciliation against prior prescription
    comparison = compare_prescriptions(prescription, previous_prescription)
    prescription.comparison_data = comparison

    # Persist MedGuard SafetyAlerts into `safety_alerts`
    safety = prescription.clinical_safety or {}
    for inter in safety.get("interactions", []):
        db.session.add(SafetyAlert(
            user_id=user_id,
            profile_id=profile.id,
            prescription_id=prescription.id,
            alert_category="drug_interaction",
            severity=inter.get("severity", "moderate"),
            title=inter.get("title", "Drug-Drug Interaction"),
            description=f"{inter.get('drug_a')} + {inter.get('drug_b')}: {inter.get('mechanism')} {inter.get('management', '')}",
            affected_medicines_json=json.dumps([inter.get("drug_a"), inter.get("drug_b")]),
            source_citation=inter.get("source"),
            requires_clinician_review=True,
        ))
    for dup in safety.get("duplicates", []):
        db.session.add(SafetyAlert(
            user_id=user_id,
            profile_id=profile.id,
            prescription_id=prescription.id,
            alert_category="duplicate_ingredient",
            severity=dup.get("severity", "high"),
            title=dup.get("therapeutic_class", "Duplicate Active Ingredient"),
            description=dup.get("message", ""),
            affected_medicines_json=json.dumps(dup.get("medicines", [])),
            source_citation=dup.get("source"),
            requires_clinician_review=True,
        ))
    p_ctx = safety.get("patient_context") or {}
    for p_alert in (p_ctx.get("clinical_alerts", []) if isinstance(p_ctx, dict) else []):
        if isinstance(p_alert, dict):
            db.session.add(SafetyAlert(
                user_id=user_id,
                profile_id=profile.id,
                prescription_id=prescription.id,
                alert_category=p_alert.get("type", "patient_context"),
                severity=p_alert.get("severity", "high"),
                title=p_alert.get("title", "Clinical Safety Alert"),
                description=p_alert.get("message", ""),
                affected_medicines_json=json.dumps([p_alert.get("medicine")] if p_alert.get("medicine") else []),
                source_citation=p_alert.get("source"),
                requires_clinician_review=True,
            ))

    db.session.commit()
    return prescription


@prescription_bp.route("/upload", methods=["GET", "POST"])
@login_required
@rate_limit(limit_count=10, per_seconds=60)
def upload():
    """Upload prescription image or PDF for AI-assisted extraction (verification required before scheduling)."""
    user_id = session["user_id"]
    profiles = Profile.query.filter_by(user_id=user_id).all()
    active_profile_id = session.get("active_profile_id")

    if request.method == "POST":
        profile_id = request.form.get("profile_id") or active_profile_id
        if not profile_id:
            first_profile = Profile.query.filter_by(user_id=user_id).first()
            if first_profile:
                profile_id = first_profile.id
            else:
                flash("Please create a profile before uploading documents.", "warning")
                return redirect(url_for("profiles.index"))

        profile = Profile.query.filter_by(id=profile_id, user_id=user_id).first_or_404()

        if "prescription_file" not in request.files:
            flash("No file provided in upload.", "danger")
            return redirect(request.url)

        file_obj = request.files["prescription_file"]
        if not file_obj or file_obj.filename == "":
            flash("No file selected.", "danger")
            return redirect(request.url)

        document_type = (request.form.get("document_type") or "outpatient_prescription").strip()
        facility_name = (request.form.get("facility_name") or "").strip()

        try:
            file_meta = save_uploaded_file(file_obj, user_id=user_id)
            prescription = persist_analyzed_document(
                file_meta=file_meta,
                user_id=user_id,
                profile=profile,
                document_type=document_type,
                facility_name=facility_name,
            )

            # CRITICAL SAFETY FIX (Problem 01): Do NOT activate schedules automatically on upload!
            create_notification(
                user_id=user_id,
                profile_id=profile.id,
                prescription_id=prescription.id,
                title="Document Extracted — Verification Required",
                message=f"'{prescription.original_filename}' analyzed. Review extracted medications side-by-side against the original scan before activating schedules.",
                notification_type="verification_required",
            )

            record_audit("DOCUMENT_UPLOAD_EXTRACTED", "prescription", prescription.id, {
                "document_type": document_type,
                "medicines_extracted": prescription.medicines.count(),
                "schedules_auto_activated": 0,
            })

            if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({
                    "status": "success",
                    "prescription_id": prescription.id,
                    "redirect_url": url_for("prescriptions.result", prescription_id=prescription.id),
                })

            flash("Document extracted cleanly. Please review and confirm each medication against your original document before activating reminders.", "info")
            return redirect(url_for("prescriptions.result", prescription_id=prescription.id))

        except Exception as e:
            db.session.rollback()
            logger.error(f"Prescription processing error: {e}")
            record_audit("PRESCRIPTION_UPLOAD_FAILED", "prescription", None, {"error": str(e)[:400]})

            err_msg = "Document extraction failed. Please ensure the image/PDF is readable and try again."
            if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"status": "error", "message": err_msg}), 400

            flash(err_msg, "danger")
            return redirect(url_for("prescriptions.upload"))

    return render_template(
        "prescriptions/upload.html",
        profiles=profiles,
        active_profile_id=active_profile_id,
    )


@prescription_bp.route("/<int:prescription_id>/document", methods=["GET"])
@login_required
def serve_document_preview(prescription_id):
    """Securely stream uploaded original prescription image/PDF (or rendered first page) for side-by-side review."""
    user_id = session["user_id"]
    prescription = Prescription.query.filter_by(id=prescription_id, user_id=user_id).first_or_404()

    try:
        file_path = get_safe_file_path(prescription.stored_filename, folder_type="prescriptions")
        if not file_path.exists():
            abort(404)

        if prescription.file_type == "pdf":
            # Look for rendered enhanced PNG preview in PROCESSED_FOLDER for seamless <img> display
            stem = Path(prescription.stored_filename).stem
            processed_dir = Path(current_app.config["PROCESSED_FOLDER"])
            candidates = sorted(processed_dir.glob(f"u{user_id}_{stem}_p1*"))
            for cand in candidates:
                if cand.suffix.lower() in {".png", ".jpg", ".jpeg"}:
                    return send_file(str(cand))

        return send_file(str(file_path))
    except PermissionError:
        abort(403)
    except Exception:
        abort(404)


@prescription_bp.route("/<int:prescription_id>/result", methods=["GET"])
@login_required
def result(prescription_id):
    """
    Human-in-the-loop Verification & Reconciliation Workspace.
    - Displays original document side-by-side with extracted medication fields.
    - Never fabricates missing slot values or creates unverified schedules automatically.
    """
    user_id = session["user_id"]
    prescription = Prescription.query.filter_by(id=prescription_id, user_id=user_id).first_or_404()
    medicines = prescription.medicines.all()
    saved_alerts = SafetyAlert.query.filter_by(prescription_id=prescription.id).all()

    return render_template(
        "prescriptions/result.html",
        prescription=prescription,
        medicines=medicines,
        saved_alerts=saved_alerts,
    )


@prescription_bp.route("/<int:prescription_id>/verify", methods=["POST"])
@login_required
def verify_prescription(prescription_id):
    """
    Save human-in-the-loop transcription confirmation or clinician escalation.
    - Keeps original AI extraction completely immutable.
    - Records granular VerificationEvent audit rows per field/decision.
    - Calls verification-gated `save_schedules_for_prescription()` which ONLY activates
      schedules for medicines passing all completeness & confirmation checks.
    """
    user_id = session["user_id"]
    prescription = Prescription.query.filter_by(id=prescription_id, user_id=user_id).first_or_404()

    form_data = request.form
    reviewer_role = (form_data.get("reviewer_role") or "patient").strip()
    if reviewer_role not in {"patient", "caregiver", "clinician"}:
        reviewer_role = "patient"

    medicines = prescription.medicines.all()
    any_escalated = False
    all_confirmed = True

    def _float_or_none(val):
        if val is None or str(val).strip() == "":
            return None
        try:
            num = float(val)
            return num if num >= 0 else None
        except ValueError:
            return None

    for med in medicines:
        prefix = f"med_{med.id}_"
        action = (form_data.get(f"{prefix}action") or "confirm").strip()
        v_name = (form_data.get(f"{prefix}name") or "").strip() or None
        v_strength = (form_data.get(f"{prefix}strength") or "").strip() or None
        v_form = (form_data.get(f"{prefix}form") or "").strip() or None
        v_dosage = (form_data.get(f"{prefix}dosage") or "").strip() or None
        v_frequency = (form_data.get(f"{prefix}frequency") or "").strip() or None
        v_food = (form_data.get(f"{prefix}food") or "").strip() or None
        v_duration_raw = (form_data.get(f"{prefix}duration") or "").strip()
        v_notes = (form_data.get(f"{prefix}notes") or "").strip() or None
        v_discontinued = form_data.get(f"{prefix}discontinued") == "on"

        v_m = _float_or_none(form_data.get(f"{prefix}morning"))
        v_a = _float_or_none(form_data.get(f"{prefix}afternoon"))
        v_e = _float_or_none(form_data.get(f"{prefix}evening"))
        v_n = _float_or_none(form_data.get(f"{prefix}night"))
        v_duration = int(v_duration_raw) if v_duration_raw.isdigit() and int(v_duration_raw) > 0 else None

        # Log field-level verification events against original extraction
        field_checks = [
            ("name", med.name, v_name),
            ("strength", med.strength, v_strength),
            ("dosage", med.dosage, v_dosage),
            ("frequency", med.frequency, v_frequency),
            ("duration_days", str(med.duration_days) if med.duration_days is not None else None, str(v_duration) if v_duration is not None else None),
            ("food_instruction", med.food_instruction, v_food),
        ]
        for fname, orig_v, new_v in field_checks:
            if (orig_v or "") != (new_v or "") and new_v is not None:
                db.session.add(VerificationEvent(
                    user_id=user_id,
                    prescription_id=prescription.id,
                    medicine_id=med.id,
                    reviewer_role=reviewer_role,
                    field_name=fname,
                    original_value=orig_v,
                    verified_value=new_v,
                    action="field_amended",
                    notes=v_notes,
                ))

        med.verified_name = v_name or med.name
        med.verified_strength = v_strength if v_strength is not None else med.strength
        med.verified_form = v_form if v_form is not None else med.form
        med.verified_dosage = v_dosage if v_dosage is not None else med.dosage
        med.verified_frequency = v_frequency if v_frequency is not None else med.frequency
        med.verified_food_instruction = v_food if v_food is not None else med.food_instruction
        med.verified_morning = v_m
        med.verified_afternoon = v_a
        med.verified_evening = v_e
        med.verified_night = v_n
        med.verified_duration_days = v_duration if v_duration is not None else med.duration_days
        med.is_explicitly_discontinued = v_discontinued
        med.verification_notes = v_notes
        med.verifier_role = reviewer_role
        med.verified_at = datetime.now(timezone.utc)

        if action == "escalate":
            any_escalated = True
            all_confirmed = False
            med.is_user_verified = False
            med.human_verification_status = "escalated_to_clinician"
            med.verification_status = "unclear"
            db.session.add(VerificationEvent(
                user_id=user_id,
                prescription_id=prescription.id,
                medicine_id=med.id,
                reviewer_role=reviewer_role,
                field_name="medicine_order",
                original_value=med.name,
                verified_value="escalated",
                action="escalated_to_clinician",
                notes=v_notes or "Escalated for physician or pharmacist confirmation.",
            ))
        else:
            med.is_user_verified = True
            med.human_verification_status = "transcription_confirmed"
            med.verification_status = "human_verified"
            db.session.add(VerificationEvent(
                user_id=user_id,
                prescription_id=prescription.id,
                medicine_id=med.id,
                reviewer_role=reviewer_role,
                field_name="medicine_order",
                original_value=med.name,
                verified_value=med.verified_name,
                action="transcription_confirmed",
                notes=v_notes,
            ))

        # Sync associated MedicationOrder status
        order = MedicationOrder.query.filter_by(medicine_id=med.id).first()
        if order:
            order.human_verification_status = med.human_verification_status
            order.strength = med.display_strength
            order.dosage_form = med.display_form
            order.dose_quantity = med.display_dosage
            order.frequency_text = med.display_frequency
            order.duration_days = med.display_duration_days
            order.food_instruction = med.display_food_instruction
            order.is_explicitly_discontinued = med.is_explicitly_discontinued

    prescription.has_unclear_fields = any_escalated or any(bool(m.missing_fields) for m in medicines)
    prescription.verification_gate_status = (
        "escalated" if any_escalated else ("transcription_confirmed" if all_confirmed and not prescription.has_unclear_fields else "partially_verified")
    )
    db.session.commit()

    # Enforce strict Verification Gate when generating schedules
    gate_result = save_schedules_for_prescription(prescription, user_id=user_id)
    created_scheds = gate_result["created"]
    blocked_meds = gate_result["blocked"]

    for b in blocked_meds:
        order = MedicationOrder.query.filter_by(medicine_id=b["medicine_id"]).first()
        if order:
            order.schedule_eligible = False
    for m in medicines:
        order = MedicationOrder.query.filter_by(medicine_id=m.id).first()
        if order and m.id not in {b["medicine_id"] for b in blocked_meds}:
            order.schedule_eligible = True
    db.session.commit()

    if created_scheds:
        create_notification(
            user_id=user_id,
            profile_id=prescription.profile_id,
            prescription_id=prescription.id,
            title="Verified Schedules Activated",
            message=f"{len(created_scheds)} reminder slot(s) activated for verified medicines; {len(blocked_meds)} item(s) held by safety gate.",
            notification_type="schedule_reminder",
        )

    record_audit("PRESCRIPTION_VERIFIED", "prescription", prescription.id, {
        "schedules_created": len(created_scheds),
        "schedules_blocked": len(blocked_meds),
        "reviewer_role": reviewer_role,
    })

    if blocked_meds:
        flash(
            f"Saved verification: {len(created_scheds)} schedule slot(s) activated. "
            f"{len(blocked_meds)} medicine(s) remain blocked from scheduling due to missing/escalated fields.",
            "warning",
        )
        return redirect(url_for("prescriptions.result", prescription_id=prescription.id))

    flash(f"Transcription confirmed! {len(created_scheds)} verified schedule reminder(s) generated.", "success")
    return redirect(url_for("schedule.index"))


@prescription_bp.route("/history", methods=["GET"])
@login_required
def history():
    """Display history of uploaded prescriptions and discharge documents."""
    user_id = session["user_id"]
    query_search = (request.args.get("search") or "").strip()
    profile_id = request.args.get("profile_id")

    query = Prescription.query.filter_by(user_id=user_id)

    if profile_id and profile_id.isdigit():
        query = query.filter_by(profile_id=int(profile_id))

    if query_search:
        term = f"%{query_search}%"
        query = query.filter(
            (Prescription.patient_name.ilike(term))
            | (Prescription.doctor_name.ilike(term))
            | (Prescription.original_filename.ilike(term))
        )

    prescriptions = query.order_by(Prescription.created_at.desc()).all()
    profiles = Profile.query.filter_by(user_id=user_id).all()

    return render_template(
        "prescriptions/history.html",
        prescriptions=prescriptions,
        profiles=profiles,
        selected_profile_id=int(profile_id) if profile_id and profile_id.isdigit() else None,
        search_query=query_search,
    )


@prescription_bp.route("/<int:prescription_id>/delete", methods=["POST"])
@login_required
def delete_prescription(prescription_id):
    """Delete prescription and all associated records."""
    user_id = session["user_id"]
    prescription = Prescription.query.filter_by(id=prescription_id, user_id=user_id).first_or_404()

    db.session.delete(prescription)
    db.session.commit()

    record_audit("PRESCRIPTION_DELETE", "prescription", prescription_id)
    flash("Document record deleted.", "info")
    return redirect(url_for("prescriptions.history"))


@prescription_bp.route("/api/<int:prescription_id>", methods=["GET"])
@login_required
def api_get_prescription(prescription_id):
    """Return JSON details of prescription and traceability fields."""
    user_id = session["user_id"]
    prescription = Prescription.query.filter_by(id=prescription_id, user_id=user_id).first_or_404()
    return jsonify(serialize_prescription(prescription, include_medicines=True))


@prescription_bp.route("/<int:prescription_id>/doctor-report", methods=["GET"])
@login_required
def doctor_report(prescription_id):
    """Printable clinical handover summary report for attending physician or pharmacist review."""
    user_id = session["user_id"]
    prescription = Prescription.query.filter_by(id=prescription_id, user_id=user_id).first_or_404()
    medicines = prescription.medicines.all()
    profile = prescription.profile

    from app.services.medication.adherence_service import calculate_adherence_metrics
    adherence = calculate_adherence_metrics(user_id, profile_id=profile.id if profile else None, days=14)
    allergies = AllergyRecord.query.filter_by(user_id=user_id, profile_id=profile.id).all() if profile else []

    return render_template(
        "prescriptions/doctor_report.html",
        prescription=prescription,
        medicines=medicines,
        profile=profile,
        allergies=allergies,
        adherence=adherence,
        today=datetime.now(timezone.utc).strftime("%d %B %Y"),
    )
