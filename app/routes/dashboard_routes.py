from datetime import date, datetime
from flask import Blueprint, render_template, session, redirect, url_for
from app.models.prescription import Prescription
from app.models.schedule import Schedule
from app.models.medicine import Medicine
from app.models.medication_log import MedicationLog
from app.models.profile import Profile
from app.models.v2_models import ReconciliationSession, SafetyAlert, AllergyRecord
from app.utils.security import login_required
from app.services.medication.adherence_service import calculate_adherence_metrics
from app.services.pricing.price_service import get_estimated_price
from app.services.notifications.notification_service import get_user_notifications
from app.utils.logger import get_logger

logger = get_logger()
dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/preview", methods=["GET"])
@dashboard_bp.route("/", methods=["GET"])
def root():
    """Root route: renders landing page for guests, redirects to dashboard for signed-in users."""
    if "user_id" in session:
        return redirect(url_for("dashboard.index"))
    return render_template("landing.html")


@dashboard_bp.route("/dashboard", methods=["GET"])
@login_required
def index():
    """
    MediLens 2.0 Medication Safety & Care Continuity Hub:
    1. Verified Active Daily Doses & Logs
    2. Human Verification Gate Queue (pending confirmation)
    3. Latest Discharge / Cross-Document Reconciliation Status
    4. Active MedGuard Safety Alerts
    5. 7-Day Adherence Metrics
    6. Exact Strength/Form PMBI Jan Aushadhi Affordability Reference
    """
    user_id = session["user_id"]
    active_profile_id = session.get("active_profile_id")

    profiles = Profile.query.filter_by(user_id=user_id).all()
    active_profile = Profile.query.get(active_profile_id) if active_profile_id else (profiles[0] if profiles else None)

    today = date.today()
    schedules_query = Schedule.query.filter_by(user_id=user_id, is_active=True)
    if active_profile:
        schedules_query = schedules_query.filter_by(profile_id=active_profile.id)
    active_schedules = schedules_query.order_by(Schedule.reminder_time.asc()).all()

    today_logs = MedicationLog.query.filter_by(user_id=user_id, scheduled_date=today).all()
    logs_map = {l.schedule_id: l.action for l in today_logs}

    today_medicines = []
    for s in active_schedules:
        s_data = s.to_dict()
        s_data["today_status"] = logs_map.get(s.id, "pending")
        today_medicines.append(s_data)

    now_time = datetime.now().strftime("%H:%M")
    next_medicine = next((s for s in today_medicines if s["reminder_time"] >= now_time and s["today_status"] == "pending"), None)
    if not next_medicine and today_medicines:
        next_medicine = today_medicines[0]

    p_query = Prescription.query.filter_by(user_id=user_id)
    if active_profile:
        p_query = p_query.filter_by(profile_id=active_profile.id)
    latest_prescription = p_query.order_by(Prescription.created_at.desc()).first()

    # Latest reconciliation session
    r_query = ReconciliationSession.query.filter_by(user_id=user_id)
    if active_profile:
        r_query = r_query.filter_by(profile_id=active_profile.id)
    latest_reconciliation = r_query.order_by(ReconciliationSession.created_at.desc()).first()

    # Active MedGuard alerts
    a_query = SafetyAlert.query.filter_by(user_id=user_id, acknowledged=False)
    if active_profile:
        a_query = a_query.filter_by(profile_id=active_profile.id)
    active_safety_alerts = a_query.order_by(SafetyAlert.created_at.desc()).limit(5).all()

    adherence = calculate_adherence_metrics(user_id, profile_id=active_profile.id if active_profile else None, days=7)

    # Items awaiting human verification confirmation before schedules can activate
    pending_verifications_query = Medicine.query.join(Medicine.prescription).filter(
        Medicine.prescription.has(user_id=user_id),
        Medicine.is_user_verified == False,
    )
    if active_profile:
        pending_verifications_query = pending_verifications_query.filter(Medicine.profile_id == active_profile.id)
    pending_verifications = pending_verifications_query.all()

    # Allergy count for active profile
    allergy_count = AllergyRecord.query.filter_by(
        user_id=user_id,
        profile_id=active_profile.id,
    ).count() if active_profile else 0

    # Exact PMBI affordability references
    cost_items = []
    for s in active_schedules:
        if s.medicine:
            pricing = get_estimated_price(
                s.medicine.generic_name or s.medicine.display_name,
                s.medicine.display_strength or "",
                dosage_form=s.medicine.display_form or "",
            )
            if pricing.get("status") == "verified":
                cost_items.append({
                    "medicine_name": s.medicine.display_name,
                    "generic_price": pricing.get("generic_price"),
                    "brand_price": pricing.get("brand_mrp"),
                    "source": pricing.get("source"),
                })

    unique_costs = list({item["medicine_name"]: item for item in cost_items}.values())
    notifications = get_user_notifications(user_id, limit=5)

    return render_template(
        "dashboard.html",
        active_profile=active_profile,
        profiles=profiles,
        today_medicines=today_medicines,
        next_medicine=next_medicine,
        latest_prescription=latest_prescription,
        latest_reconciliation=latest_reconciliation,
        active_safety_alerts=active_safety_alerts,
        allergy_count=allergy_count,
        adherence=adherence,
        pending_verifications=pending_verifications,
        unique_costs=unique_costs,
        notifications=notifications,
        today_formatted=today.strftime("%A, %d %B %Y"),
    )
