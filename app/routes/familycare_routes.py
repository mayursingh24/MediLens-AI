import json
import secrets
from datetime import datetime, timezone
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, abort
from app.extensions import db
from app.models.profile import Profile
from app.models.medicine import Medicine
from app.models.prescription import Prescription
from app.models.schedule import Schedule
from app.models.v2_models import (
    CaregiverAccess,
    AllergyRecord,
    ReconciliationSession,
    ReconciliationItem,
    VerificationEvent,
    SafetyAlert,
)
from app.services.medication.adherence_service import calculate_adherence_metrics
from app.services.pricing.price_service import (
    get_estimated_price,
    list_pmbi_catalog,
    PMBI_SOURCE_NAME,
    PMBI_SOURCE_DATE,
    SWITCH_CAUTION_NOTICE,
)
from app.utils.security import login_required, record_audit

familycare_bp = Blueprint("familycare", __name__)


@familycare_bp.route("/familycare", methods=["GET"])
@login_required
def dashboard():
    """FamilyCare — Permissioned Caregiver Access, Family Adherence Summary & Shareable Care Reports."""
    user_id = session["user_id"]
    profiles = Profile.query.filter_by(user_id=user_id).order_by(Profile.is_default.desc(), Profile.created_at.asc()).all()

    profile_summaries = []
    for p in profiles:
        adh = calculate_adherence_metrics(user_id, profile_id=p.id, days=7)
        verified_meds = Medicine.query.filter_by(profile_id=p.id, is_user_verified=True).count()
        pending_meds = Medicine.query.filter_by(profile_id=p.id, is_user_verified=False).count()
        allergies = AllergyRecord.query.filter_by(user_id=user_id, profile_id=p.id).all()
        alerts_cnt = SafetyAlert.query.filter_by(user_id=user_id, profile_id=p.id, acknowledged=False).count()
        profile_summaries.append({
            "profile": p,
            "adherence": adh,
            "verified_meds": verified_meds,
            "pending_meds": pending_meds,
            "allergies": allergies,
            "alerts_count": alerts_cnt,
        })

    caregiver_grants = CaregiverAccess.query.filter_by(patient_user_id=user_id).order_by(CaregiverAccess.created_at.desc()).all()

    return render_template(
        "familycare/index.html",
        profiles=profiles,
        profile_summaries=profile_summaries,
        caregiver_grants=caregiver_grants,
    )


@familycare_bp.route("/familycare/invite", methods=["POST"])
@login_required
def grant_caregiver_access():
    """Grant permission-scoped caregiver access and create shareable read-only medication summary link."""
    user_id = session["user_id"]
    profile_id = request.form.get("profile_id")
    caregiver_name = (request.form.get("caregiver_name") or "").strip()
    caregiver_email = (request.form.get("caregiver_email") or "").strip().lower()
    relationship = (request.form.get("relationship") or "Family Caregiver").strip()
    role = (request.form.get("role") or "viewer").strip()

    if not (profile_id and caregiver_name and caregiver_email):
        flash("Caregiver name, email, and profile selection are required.", "danger")
        return redirect(url_for("familycare.dashboard"))

    profile = Profile.query.filter_by(id=int(profile_id), user_id=user_id).first_or_404()

    perms = {
        "view_medications": True,
        "view_adherence": True,
        "log_doses": role in {"dose_logger", "care_coordinator"},
        "verify_transcriptions": role == "care_coordinator",
        "export_report": True,
    }
    token = secrets.token_urlsafe(24)

    grant = CaregiverAccess(
        patient_user_id=user_id,
        profile_id=profile.id,
        caregiver_name=caregiver_name,
        caregiver_email=caregiver_email,
        relationship=relationship,
        role=role,
        permissions_json=json.dumps(perms),
        consent_status="active",
        share_token=token,
    )
    db.session.add(grant)
    db.session.commit()

    record_audit("CAREGIVER_ACCESS_GRANTED", "caregiver_access", grant.id, {"role": role, "profile_id": profile.id})
    flash(f"Caregiver permissions activated for {caregiver_name} ({role.replace('_', ' ')}).", "success")
    return redirect(url_for("familycare.dashboard"))


@familycare_bp.route("/familycare/<int:grant_id>/revoke", methods=["POST"])
@login_required
def revoke_caregiver_access(grant_id):
    """Revoke previously granted caregiver permission immediately."""
    user_id = session["user_id"]
    grant = CaregiverAccess.query.filter_by(id=grant_id, patient_user_id=user_id).first_or_404()
    grant.consent_status = "revoked"
    db.session.commit()
    record_audit("CAREGIVER_ACCESS_REVOKED", "caregiver_access", grant.id)
    flash(f"Revoked caregiver access for {grant.caregiver_name}.", "info")
    return redirect(url_for("familycare.dashboard"))


@familycare_bp.route("/care-report/<string:share_token>", methods=["GET"])
def shared_care_report(share_token):
    """
    Low-bandwidth, accessible, shareable read-only Medication Care Summary
    protected by active revocable caregiver share token.
    """
    grant = CaregiverAccess.query.filter_by(share_token=share_token, consent_status="active").first()
    if not grant:
        abort(404)

    profile = Profile.query.get_or_404(grant.profile_id)
    verified_meds = Medicine.query.filter_by(
        profile_id=profile.id,
        is_user_verified=True,
        is_explicitly_discontinued=False,
    ).order_by(Medicine.created_at.desc()).all()
    schedules = Schedule.query.filter_by(profile_id=profile.id, is_active=True).order_by(Schedule.reminder_time.asc()).all()
    allergies = AllergyRecord.query.filter_by(profile_id=profile.id).all()
    adherence = calculate_adherence_metrics(grant.patient_user_id, profile_id=profile.id, days=7)

    return render_template(
        "familycare/shared_report.html",
        grant=grant,
        profile=profile,
        verified_meds=verified_meds,
        schedules=schedules,
        allergies=allergies,
        adherence=adherence,
        today=datetime.now(timezone.utc).strftime("%d %B %Y"),
    )


@familycare_bp.route("/affordability", methods=["GET"])
@login_required
def affordability():
    """Smart Affordability Engine — Exact strength & form PMBI MRP transparency comparison."""
    user_id = session["user_id"]
    active_profile_id = session.get("active_profile_id")

    query = Medicine.query.join(Medicine.prescription).filter(
        Medicine.prescription.has(user_id=user_id),
        Medicine.is_explicitly_discontinued == False,
    )
    if active_profile_id:
        query = query.filter(Medicine.profile_id == active_profile_id)
    patient_meds = query.order_by(Medicine.created_at.desc()).all()

    comparisons = []
    seen = set()
    total_brand_monthly = 0.0
    total_ja_monthly = 0.0

    for med in patient_meds:
        key = f"{(med.generic_name or med.display_name).lower()}::{med.display_strength or ''}"
        if key in seen:
            continue
        seen.add(key)

        slots = [med.effective_morning, med.effective_afternoon, med.effective_evening, med.effective_night]
        daily_sum = sum(s for s in slots if s is not None and s > 0)
        daily_units = daily_sum if daily_sum > 0 else 1.0

        pr = get_estimated_price(
            med.generic_name or med.display_name,
            med.display_strength or "",
            dosage_form=med.display_form or "",
            daily_units=daily_units,
        )
        if pr.get("status") == "verified":
            total_brand_monthly += float(pr.get("estimated_monthly_brand") or 0.0)
            total_ja_monthly += float(pr.get("estimated_monthly_jan_aushadhi") or 0.0)
        comparisons.append({"medicine": med, "pricing": pr, "daily_units": daily_units})

    catalog = list_pmbi_catalog()
    return render_template(
        "familycare/affordability.html",
        comparisons=comparisons,
        catalog=catalog,
        total_brand_monthly=round(total_brand_monthly, 2),
        total_ja_monthly=round(total_ja_monthly, 2),
        source_name=PMBI_SOURCE_NAME,
        source_date=PMBI_SOURCE_DATE,
        switch_caution=SWITCH_CAUTION_NOTICE,
    )


@familycare_bp.route("/timeline", methods=["GET"])
@login_required
def timeline():
    """
    Patient Health Timeline (P1 #09):
    Chronological record of prescriptions, discharge summaries, medication reconciliations,
    allergies, and human verifications — every event retains its source and date.
    """
    user_id = session["user_id"]
    active_profile_id = session.get("active_profile_id")

    profiles = Profile.query.filter_by(user_id=user_id).all()
    p_id = request.args.get("profile_id")
    target_profile_id = int(p_id) if p_id and p_id.isdigit() else active_profile_id

    events = []

    rx_q = Prescription.query.filter_by(user_id=user_id)
    if target_profile_id:
        rx_q = rx_q.filter_by(profile_id=target_profile_id)
    for rx in rx_q.all():
        events.append({
            "timestamp": rx.created_at,
            "date_label": rx.prescription_date or rx.created_at.strftime("%Y-%m-%d"),
            "category": "Document" if rx.document_type != "discharge_summary" else "Hospital Discharge",
            "title": f"{rx.document_type.replace('_', ' ').title()}: {rx.original_filename}",
            "detail": f"Clinician: Dr. {rx.doctor_name or 'Not specified'} · Facility: {rx.facility_name or 'Not specified'} · {rx.medicines.count()} extracted item(s)",
            "source": rx.original_filename,
            "link": url_for("prescriptions.result", prescription_id=rx.id),
        })

    rec_q = ReconciliationSession.query.filter_by(user_id=user_id)
    if target_profile_id:
        rec_q = rec_q.filter_by(profile_id=target_profile_id)
    for rs in rec_q.all():
        meta = json.loads(rs.summary_json or "{}")
        events.append({
            "timestamp": rs.created_at,
            "date_label": rs.created_at.strftime("%Y-%m-%d"),
            "category": "Medication Change",
            "title": rs.title,
            "detail": meta.get("summary", "Cross-document reconciliation completed"),
            "source": f"Reconciliation Session #{rs.id}",
            "link": url_for("reconciliation.detail", session_id=rs.id),
        })

    allergy_q = AllergyRecord.query.filter_by(user_id=user_id)
    if target_profile_id:
        allergy_q = allergy_q.filter_by(profile_id=target_profile_id)
    for al in allergy_q.all():
        events.append({
            "timestamp": al.created_at,
            "date_label": al.created_at.strftime("%Y-%m-%d"),
            "category": "Allergy History",
            "title": f"Allergy Recorded: {al.allergen_name} ({al.severity})",
            "detail": f"Class: {al.allergen_class or 'General'} · Reaction: {al.reaction_description or 'Not documented'}",
            "source": al.verified_by or "Patient Profile",
            "link": url_for("profiles.index"),
        })

    ver_q = VerificationEvent.query.filter_by(user_id=user_id).order_by(VerificationEvent.created_at.desc()).limit(30)
    for ve in ver_q:
        events.append({
            "timestamp": ve.created_at,
            "date_label": ve.created_at.strftime("%Y-%m-%d"),
            "category": "Verification Audit",
            "title": f"{ve.action.replace('_', ' ').title()}: {ve.field_name}",
            "detail": f"Original: {ve.original_value or 'empty'} -> Confirmed: {ve.verified_value or 'unchanged'} ({ve.reviewer_role})",
            "source": f"Reviewer ({ve.reviewer_role})",
            "link": url_for("prescriptions.result", prescription_id=ve.prescription_id) if ve.prescription_id else None,
        })

    events.sort(key=lambda e: e["timestamp"], reverse=True)
    return render_template(
        "familycare/timeline.html",
        events=events,
        profiles=profiles,
        active_profile_id=target_profile_id,
    )
