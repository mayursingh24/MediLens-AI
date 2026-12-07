import json
from datetime import datetime, timezone
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify
from app.extensions import db
from app.models.prescription import Prescription
from app.models.medicine import Medicine
from app.models.profile import Profile
from app.models.v2_models import (
    ReconciliationSession,
    ReconciliationItem,
    AllergyRecord,
    SafetyAlert,
    VerificationEvent,
)
from app.routes.prescription_routes import persist_analyzed_document
from app.services.drug_registry.abdm_service import resolve_medicine_identity
from app.services.medication.reconciliation_service import reconcile_medication_lists
from app.utils.file_handler import save_uploaded_file
from app.utils.security import login_required, record_audit
from app.utils.logger import get_logger

logger = get_logger()
reconciliation_bp = Blueprint("reconciliation", __name__, url_prefix="/reconciliation")


def _persist_reconciliation_session(
    user_id: int,
    profile: Profile,
    old_prescription: Prescription,
    new_prescription: Prescription,
    title: str,
    is_synthetic_demo: bool = False,
) -> ReconciliationSession:
    """Execute ABDM + MedGuard reconciliation between two prescriptions and persist items & safety alerts."""
    old_meds = old_prescription.medicines.all()
    new_meds = new_prescription.medicines.all()

    structured_allergies = [
        a.to_dict() for a in AllergyRecord.query.filter_by(user_id=user_id, profile_id=profile.id).all()
    ]

    rec_output = reconcile_medication_lists(
        old_medicines=old_meds,
        new_medicines=new_meds,
        profile_data=profile.to_dict(),
        structured_allergies=structured_allergies,
        old_doc_meta={
            "id": old_prescription.id,
            "filename": old_prescription.original_filename,
            "document_type": old_prescription.document_type,
            "date": old_prescription.prescription_date,
        },
        new_doc_meta={
            "id": new_prescription.id,
            "filename": new_prescription.original_filename,
            "document_type": new_prescription.document_type,
            "date": new_prescription.prescription_date,
        },
    )

    rec_session = ReconciliationSession(
        user_id=user_id,
        profile_id=profile.id,
        title=title,
        old_prescription_id=old_prescription.id,
        new_prescription_id=new_prescription.id,
        summary_json=json.dumps({
            "counts": rec_output["counts"],
            "summary": rec_output["summary"],
            "omission_warning": rec_output["omission_warning"],
            "old_document": rec_output["old_document"],
            "new_document": rec_output["new_document"],
        }, default=str),
        safety_summary_json=json.dumps(rec_output["combined_safety"], default=str),
        status="review_pending" if rec_output["counts"]["not_mentioned_review_required"] > 0 or rec_output["counts"]["conflicting_instructions"] > 0 else "completed",
        is_synthetic_demo=is_synthetic_demo,
    )
    db.session.add(rec_session)
    db.session.flush()

    for item in rec_output["all_items"]:
        db.session.add(ReconciliationItem(
            session_id=rec_session.id,
            user_id=user_id,
            profile_id=profile.id,
            old_prescription_id=old_prescription.id,
            new_prescription_id=new_prescription.id,
            old_medicine_id=item.get("old_medicine_id"),
            new_medicine_id=item.get("new_medicine_id"),
            canonical_ingredient=item.get("canonical_ingredient") or item["medicine_name"],
            medicine_name=item["medicine_name"],
            classification=item["classification"],
            old_summary=item.get("old_summary"),
            new_summary=item.get("new_summary"),
            diff_details_json=json.dumps(item.get("diffs", []), default=str),
            resolution_status="pending" if item.get("requires_review") else "acknowledged",
        ))

    # Persist combined post-discharge MedGuard alerts
    c_safety = rec_output["combined_safety"]
    for inter in c_safety.get("interactions", []):
        db.session.add(SafetyAlert(
            user_id=user_id,
            profile_id=profile.id,
            reconciliation_session_id=rec_session.id,
            alert_category="reconciliation_interaction",
            severity=inter.get("severity", "high"),
            title=inter.get("title", "Cross-Document Drug Interaction"),
            description=f"{inter.get('drug_a')} + {inter.get('drug_b')}: {inter.get('mechanism')} {inter.get('management', '')}",
            affected_medicines_json=json.dumps([inter.get("drug_a"), inter.get("drug_b")]),
            source_citation=inter.get("source"),
            requires_clinician_review=True,
        ))
    for dup in c_safety.get("duplicates", []):
        db.session.add(SafetyAlert(
            user_id=user_id,
            profile_id=profile.id,
            reconciliation_session_id=rec_session.id,
            alert_category="reconciliation_duplicate",
            severity=dup.get("severity", "high"),
            title=dup.get("therapeutic_class", "Duplicate Therapy Across Documents"),
            description=dup.get("message", ""),
            affected_medicines_json=json.dumps(dup.get("medicines", [])),
            source_citation=dup.get("source"),
            requires_clinician_review=True,
        ))
    for al in c_safety.get("allergy_alerts", []):
        db.session.add(SafetyAlert(
            user_id=user_id,
            profile_id=profile.id,
            reconciliation_session_id=rec_session.id,
            alert_category="allergy_conflict",
            severity=al.get("severity", "critical"),
            title=al.get("title", "Allergy Conflict"),
            description=al.get("message", ""),
            affected_medicines_json=json.dumps([al.get("medicine")] if al.get("medicine") else []),
            source_citation=al.get("source"),
            requires_clinician_review=True,
        ))

    db.session.commit()
    return rec_session


@reconciliation_bp.route("/", methods=["GET"])
@login_required
def index():
    """Discharge-to-Home Medication Reconciliation Workspace & Session History."""
    user_id = session["user_id"]
    active_profile_id = session.get("active_profile_id")

    profiles = Profile.query.filter_by(user_id=user_id).all()
    p_query = Prescription.query.filter_by(user_id=user_id, status="completed")
    if active_profile_id:
        p_query = p_query.filter_by(profile_id=active_profile_id)
    prescriptions = p_query.order_by(Prescription.created_at.desc()).all()

    r_query = ReconciliationSession.query.filter_by(user_id=user_id)
    if active_profile_id:
        r_query = r_query.filter_by(profile_id=active_profile_id)
    sessions = r_query.order_by(ReconciliationSession.created_at.desc()).all()

    return render_template(
        "reconciliation/index.html",
        profiles=profiles,
        active_profile_id=active_profile_id,
        prescriptions=prescriptions,
        sessions=sessions,
    )


@reconciliation_bp.route("/compare", methods=["POST"])
@login_required
def compare_documents():
    """Run cross-document reconciliation either from two saved prescriptions OR two freshly uploaded documents."""
    user_id = session["user_id"]
    profile_id = request.form.get("profile_id") or session.get("active_profile_id")
    profile = Profile.query.filter_by(id=profile_id, user_id=user_id).first() if profile_id else Profile.query.filter_by(user_id=user_id).first()
    if not profile:
        flash("Create a patient profile first.", "warning")
        return redirect(url_for("profiles.index"))

    mode = request.form.get("mode", "existing")
    title = (request.form.get("title") or "Hospital Discharge Reconciliation").strip()

    try:
        if mode == "upload":
            old_file = request.files.get("baseline_file")
            new_file = request.files.get("discharge_file")
            if not (old_file and old_file.filename and new_file and new_file.filename):
                flash("Upload both the Prior Medication List and the Hospital Discharge Summary.", "danger")
                return redirect(url_for("reconciliation.index"))

            old_meta = save_uploaded_file(old_file, user_id=user_id)
            new_meta = save_uploaded_file(new_file, user_id=user_id)

            old_rx = persist_analyzed_document(
                file_meta=old_meta,
                user_id=user_id,
                profile=profile,
                document_type="previous_medication_list",
            )
            new_rx = persist_analyzed_document(
                file_meta=new_meta,
                user_id=user_id,
                profile=profile,
                document_type="discharge_summary",
            )
        else:
            old_id = request.form.get("old_prescription_id")
            new_id = request.form.get("new_prescription_id")
            if not (old_id and new_id) or old_id == new_id:
                flash("Select two distinct documents (prior medication record vs. newer discharge summary).", "warning")
                return redirect(url_for("reconciliation.index"))
            old_rx = Prescription.query.filter_by(id=int(old_id), user_id=user_id).first_or_404()
            new_rx = Prescription.query.filter_by(id=int(new_id), user_id=user_id).first_or_404()

        rec_session = _persist_reconciliation_session(
            user_id=user_id,
            profile=profile,
            old_prescription=old_rx,
            new_prescription=new_rx,
            title=title,
            is_synthetic_demo=False,
        )
        record_audit("RECONCILIATION_RUN", "reconciliation", rec_session.id)
        flash("Cross-document reconciliation completed. Review flagged omissions, dose changes, and safety alerts.", "success")
        return redirect(url_for("reconciliation.detail", session_id=rec_session.id))
    except Exception as e:
        db.session.rollback()
        logger.error(f"Reconciliation error: {e}")
        flash(f"Reconciliation failed: {e}", "danger")
        return redirect(url_for("reconciliation.index"))


@reconciliation_bp.route("/synthetic-demo", methods=["POST"])
@login_required
def run_synthetic_demo():
    """
    Create an illustrative Discharge-to-Home Care reconciliation case using synthetic data
    so reviewers can inspect all 6 reconciliation states + MedGuard combined screening in one workflow.
    """
    user_id = session["user_id"]
    profile_id = session.get("active_profile_id")
    profile = Profile.query.filter_by(id=profile_id, user_id=user_id).first() if profile_id else Profile.query.filter_by(user_id=user_id).first()
    if not profile:
        flash("Please create a patient profile first.", "warning")
        return redirect(url_for("profiles.index"))

    # Create synthetic baseline document
    old_rx = Prescription(
        user_id=user_id,
        profile_id=profile.id,
        original_filename="Synthetic_Prior_Outpatient_Rx.pdf",
        stored_filename="synthetic_baseline_demo.pdf",
        file_type="pdf",
        file_size=1024,
        patient_name=profile.name,
        doctor_name="Dr. S. Kulkarni (Cardiology OPD)",
        prescription_date="2026-11-10",
        document_type="previous_medication_list",
        facility_name="City Outpatient Clinic",
        status="completed",
        ocr_quality="good",
    )
    db.session.add(old_rx)
    db.session.flush()

    baseline_entries = [
        ("Telma 40", "Telmisartan", "40 mg", "Tablet", "1 tablet", "1-0-0", 1.0, 0.0, 0.0, 0.0, 30, "After food", False, None),
        ("Glycomet 500 SR", "Metformin Hydrochloride", "500 mg", "Tablet SR", "1 tablet", "1-0-1", 1.0, 0.0, 0.0, 1.0, 30, "After food", False, None),
        ("Ecosprin 75", "Aspirin", "75 mg", "Tablet", "1 tablet", "0-1-0", 0.0, 1.0, 0.0, 0.0, 30, "After lunch", False, None),
        ("Omez 20", "Omeprazole", "20 mg", "Capsule", "1 capsule", "1-0-0", 1.0, 0.0, 0.0, 0.0, 30, "Before food", False, None),
    ]
    for name, gen, strength, form, dose, freq, m, a, e, n, dur, food, disc, spec in baseline_entries:
        abdm = resolve_medicine_identity(name, generic_name=gen, strength=strength, form=form)
        db.session.add(Medicine(
            prescription_id=old_rx.id,
            profile_id=profile.id,
            name=name,
            generic_name=abdm["canonical_generic"],
            abdm_drug_code=abdm["abdm_code"],
            normalized_ingredients=abdm["active_ingredients"],
            strength=strength,
            form=form,
            dosage=dose,
            frequency=freq,
            morning=m,
            afternoon=a,
            evening=e,
            night=n,
            duration_days=dur,
            food_instruction=food,
            is_explicitly_discontinued=disc,
            special_instruction=spec,
            confidence=86.0,
            verification_status="ocr_matched",
            human_verification_status="transcription_confirmed",
            is_user_verified=True,
        ))

    # Create synthetic hospital discharge summary
    new_rx = Prescription(
        user_id=user_id,
        profile_id=profile.id,
        original_filename="Synthetic_Hospital_Discharge_Summary.pdf",
        stored_filename="synthetic_discharge_demo.pdf",
        file_type="pdf",
        file_size=2048,
        patient_name=profile.name,
        doctor_name="Dr. M. Rao (Inpatient Internal Medicine)",
        prescription_date="2026-12-01",
        document_type="discharge_summary",
        facility_name="District General Hospital (Synthetic Demo)",
        status="completed",
        ocr_quality="good",
    )
    db.session.add(new_rx)
    db.session.flush()

    discharge_entries = [
        # Unchanged Telmisartan (matched via alternate brand Telmikind 40)
        ("Telmikind 40", "Telmisartan", "40 mg", "Tablet", "1 tablet", "1-0-0", 1.0, 0.0, 0.0, 0.0, 30, "After food", False, None),
        # Dose changed: Metformin frequency changed to 1-1-1
        ("Glycomet 500 SR", "Metformin Hydrochloride", "500 mg", "Tablet SR", "1 tablet", "1-1-1", 1.0, 1.0, 0.0, 1.0, 30, "After food", False, "Dose increased for glycemic control"),
        # Newly prescribed: Clopilet 75 (triggers CYP2C19 interaction if Omez 20 omission isn't clarified!)
        ("Clopilet 75", "Clopidogrel", "75 mg", "Tablet", "1 tablet", "1-0-0", 1.0, 0.0, 0.0, 0.0, 30, "After food", False, None),
        # Newly prescribed NSAID (illustrative interaction warning with Ecosprin 75!)
        ("Brufen 400", "Ibuprofen", "400 mg", "Tablet", "1 tablet", "1-0-1", 1.0, 0.0, 0.0, 1.0, 5, "After food", False, None),
        # Note: Ecosprin 75 & Omez 20 omitted from discharge without explicit STOP -> triggers 'not_mentioned_review_required'!
    ]
    for name, gen, strength, form, dose, freq, m, a, e, n, dur, food, disc, spec in discharge_entries:
        abdm = resolve_medicine_identity(name, generic_name=gen, strength=strength, form=form)
        db.session.add(Medicine(
            prescription_id=new_rx.id,
            profile_id=profile.id,
            name=name,
            generic_name=abdm["canonical_generic"],
            abdm_drug_code=abdm["abdm_code"],
            normalized_ingredients=abdm["active_ingredients"],
            strength=strength,
            form=form,
            dosage=dose,
            frequency=freq,
            morning=m,
            afternoon=a,
            evening=e,
            night=n,
            duration_days=dur,
            food_instruction=food,
            is_explicitly_discontinued=disc,
            special_instruction=spec,
            confidence=84.0,
            verification_status="ocr_matched",
            human_verification_status="pending_review",
            is_user_verified=False,
        ))

    db.session.commit()

    rec_session = _persist_reconciliation_session(
        user_id=user_id,
        profile=profile,
        old_prescription=old_rx,
        new_prescription=new_rx,
        title="Synthetic Illustrative Scenario — Discharge-to-Home Care",
        is_synthetic_demo=True,
    )
    flash("Loaded synthetic Discharge-to-Home illustrative scenario. Review omitted baseline drugs and MedGuard cross-document alerts.", "info")
    return redirect(url_for("reconciliation.detail", session_id=rec_session.id))


@reconciliation_bp.route("/<int:session_id>", methods=["GET"])
@login_required
def detail(session_id):
    """Display interactive Discharge-to-Home Reconciliation workspace."""
    user_id = session["user_id"]
    rec_session = ReconciliationSession.query.filter_by(id=session_id, user_id=user_id).first_or_404()
    items = rec_session.items.all()
    alerts = SafetyAlert.query.filter_by(reconciliation_session_id=rec_session.id).all()

    summary_meta = json.loads(rec_session.summary_json or "{}")
    safety_meta = json.loads(rec_session.safety_summary_json or "{}")

    grouped = {
        "not_mentioned_review_required": [],
        "conflicting_instructions": [],
        "dose_changed": [],
        "newly_prescribed": [],
        "explicitly_discontinued": [],
        "unchanged": [],
    }
    for it in items:
        grouped.setdefault(it.classification, []).append(it)

    return render_template(
        "reconciliation/detail.html",
        rec_session=rec_session,
        grouped=grouped,
        summary_meta=summary_meta,
        safety_meta=safety_meta,
        alerts=alerts,
    )


@reconciliation_bp.route("/item/<int:item_id>/resolve", methods=["POST"])
@login_required
def resolve_item(item_id):
    """Resolve an unmentioned omission or conflicting item (Confirm Active, Confirm Stopped, or Escalate)."""
    user_id = session["user_id"]
    item = ReconciliationItem.query.filter_by(id=item_id, user_id=user_id).first_or_404()

    resolution = (request.form.get("resolution") or "").strip()
    notes = (request.form.get("notes") or "").strip() or None
    if resolution not in {"confirmed_active", "confirmed_discontinued", "escalated_to_clinician"}:
        flash("Invalid resolution decision.", "danger")
        return redirect(url_for("reconciliation.detail", session_id=item.session_id))

    item.resolution_status = resolution
    item.resolution_notes = notes
    item.resolved_by_user_id = user_id
    item.resolved_at = datetime.now(timezone.utc)

    db.session.add(VerificationEvent(
        user_id=user_id,
        reconciliation_item_id=item.id,
        reviewer_role="patient",
        field_name="reconciliation_decision",
        original_value=item.classification,
        verified_value=resolution,
        action="reconciliation_resolved",
        notes=notes,
    ))
    db.session.commit()

    record_audit("RECONCILIATION_ITEM_RESOLVED", "reconciliation_item", item.id, {"resolution": resolution})
    flash(f"Updated review status for '{item.medicine_name}' to {resolution.replace('_', ' ').title()}.", "success")
    return redirect(url_for("reconciliation.detail", session_id=item.session_id))


@reconciliation_bp.route("/<int:session_id>/care-report", methods=["GET"])
@login_required
def unified_care_report(session_id):
    """Printable, accessible Unified Medication Care Report for clinician or pharmacist review."""
    user_id = session["user_id"]
    rec_session = ReconciliationSession.query.filter_by(id=session_id, user_id=user_id).first_or_404()
    profile = Profile.query.filter_by(id=rec_session.profile_id, user_id=user_id).first()
    items = rec_session.items.all()
    alerts = SafetyAlert.query.filter_by(reconciliation_session_id=rec_session.id).all()
    allergies = AllergyRecord.query.filter_by(user_id=user_id, profile_id=profile.id).all() if profile else []

    summary_meta = json.loads(rec_session.summary_json or "{}")

    return render_template(
        "reconciliation/care_report.html",
        rec_session=rec_session,
        profile=profile,
        items=items,
        alerts=alerts,
        allergies=allergies,
        summary_meta=summary_meta,
        today=datetime.now(timezone.utc).strftime("%d %B %Y"),
    )
