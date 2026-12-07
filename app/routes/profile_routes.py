from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify
from app.models.profile import Profile
from app.models.v2_models import AllergyRecord
from app.extensions import db
from app.utils.security import login_required, record_audit
from app.utils.logger import get_logger

logger = get_logger()
profile_bp = Blueprint("profiles", __name__, url_prefix="/profiles")


def _sync_allergy_records(user_id: int, profile: Profile, allergy_names: list):
    """Ensure structured AllergyRecord entries exist for every comma-listed allergy on Profile."""
    existing = {a.allergen_name.lower(): a for a in AllergyRecord.query.filter_by(user_id=user_id, profile_id=profile.id).all()}
    for name in allergy_names:
        low = name.strip().lower()
        if low and low not in existing:
            rec = AllergyRecord(
                user_id=user_id,
                profile_id=profile.id,
                allergen_name=name.strip(),
                allergen_class=name.strip(),
                severity="documented",
                verified_by="Patient / Caregiver",
            )
            db.session.add(rec)


@profile_bp.route("/", methods=["GET"])
@login_required
def index():
    """List all family profiles and structured allergy records."""
    user_id = session["user_id"]
    profiles = Profile.query.filter_by(user_id=user_id).order_by(Profile.is_default.desc(), Profile.created_at.asc()).all()
    active_profile_id = session.get("active_profile_id")
    allergy_records = AllergyRecord.query.filter_by(user_id=user_id).order_by(AllergyRecord.created_at.desc()).all()

    return render_template(
        "profiles/profiles.html",
        profiles=profiles,
        active_profile_id=active_profile_id,
        allergy_records=allergy_records,
    )


@profile_bp.route("/create", methods=["POST"])
@login_required
def create_profile():
    """Create a new family member profile."""
    user_id = session["user_id"]
    name = (request.form.get("name") or "").strip()
    relationship = (request.form.get("relationship") or "Custom").strip()
    age = request.form.get("age")
    gender = request.form.get("gender")
    weight_kg = request.form.get("weight_kg")
    allergies_raw = (request.form.get("allergies") or "").strip()
    conditions_raw = (request.form.get("conditions") or "").strip()
    pregnancy_status = request.form.get("pregnancy_status")
    notes = request.form.get("notes")

    if not name:
        flash("Profile name is required.", "danger")
        return redirect(url_for("profiles.index"))

    try:
        allergies_list = [a.strip() for a in allergies_raw.split(",") if a.strip()] if allergies_raw else []
        conditions_list = [c.strip() for c in conditions_raw.split(",") if c.strip()] if conditions_raw else []

        profile = Profile(
            user_id=user_id,
            name=name,
            relationship=relationship,
            age=int(age) if age and age.isdigit() else None,
            gender=gender,
            weight_kg=float(weight_kg) if weight_kg else None,
            pregnancy_status=pregnancy_status if pregnancy_status else None,
            notes=notes,
            is_default=False,
        )
        if allergies_list:
            profile.allergies = allergies_list
        if conditions_list:
            profile.existing_conditions = conditions_list

        db.session.add(profile)
        db.session.flush()
        if allergies_list:
            _sync_allergy_records(user_id, profile, allergies_list)
        db.session.commit()

        record_audit("PROFILE_CREATE", "profile", profile.id, {"name": name, "relationship": relationship})
        flash(f"Profile for '{name}' ({relationship}) created.", "success")
        return redirect(url_for("profiles.index"))
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error creating profile: {e}")
        flash("Failed to create profile. Please verify inputs.", "danger")
        return redirect(url_for("profiles.index"))


@profile_bp.route("/<int:profile_id>/allergies/add", methods=["POST"])
@login_required
def add_structured_allergy(profile_id):
    """Add a structured AllergyRecord row (allergen, class, reaction, severity) for a profile."""
    user_id = session["user_id"]
    profile = Profile.query.filter_by(id=profile_id, user_id=user_id).first_or_404()

    allergen_name = (request.form.get("allergen_name") or "").strip()
    allergen_class = (request.form.get("allergen_class") or "").strip() or None
    reaction = (request.form.get("reaction_description") or "").strip() or None
    severity = (request.form.get("severity") or "severe").strip()

    if not allergen_name:
        flash("Allergen name is required.", "danger")
        return redirect(url_for("profiles.index"))

    rec = AllergyRecord(
        user_id=user_id,
        profile_id=profile.id,
        allergen_name=allergen_name,
        allergen_class=allergen_class or allergen_name,
        reaction_description=reaction,
        severity=severity,
        verified_by="Documented by Account Holder",
    )
    db.session.add(rec)

    current_list = list(profile.allergies or [])
    if allergen_name.lower() not in [x.lower() for x in current_list]:
        current_list.append(allergen_name)
        profile.allergies = current_list

    db.session.commit()
    record_audit("ALLERGY_ADDED", "profile", profile.id, {"allergen": allergen_name, "severity": severity})
    flash(f"Allergy record '{allergen_name}' saved for {profile.name}.", "success")
    return redirect(url_for("profiles.index"))


@profile_bp.route("/allergies/<int:allergy_id>/delete", methods=["POST"])
@login_required
def delete_structured_allergy(allergy_id):
    """Remove a structured allergy record."""
    user_id = session["user_id"]
    rec = AllergyRecord.query.filter_by(id=allergy_id, user_id=user_id).first_or_404()
    profile = Profile.query.filter_by(id=rec.profile_id, user_id=user_id).first()
    if profile and profile.allergies:
        profile.allergies = [a for a in profile.allergies if a.lower() != rec.allergen_name.lower()]
    db.session.delete(rec)
    db.session.commit()
    flash("Allergy record removed.", "info")
    return redirect(url_for("profiles.index"))


@profile_bp.route("/<int:profile_id>/select", methods=["GET", "POST"])
@login_required
def select_profile(profile_id):
    """Switch active profile in session."""
    user_id = session["user_id"]
    profile = Profile.query.filter_by(id=profile_id, user_id=user_id).first_or_404()

    session["active_profile_id"] = profile.id
    flash(f"Switched active profile to: {profile.name} ({profile.relationship})", "info")
    return redirect(request.referrer or url_for("dashboard.index"))


@profile_bp.route("/<int:profile_id>/edit", methods=["POST"])
@login_required
def edit_profile(profile_id):
    """Update profile details."""
    user_id = session["user_id"]
    profile = Profile.query.filter_by(id=profile_id, user_id=user_id).first_or_404()

    name = (request.form.get("name") or "").strip()
    relationship = (request.form.get("relationship") or "Custom").strip()
    age = request.form.get("age")
    gender = request.form.get("gender")
    weight_kg = request.form.get("weight_kg")
    allergies_raw = (request.form.get("allergies") or "").strip()
    conditions_raw = (request.form.get("conditions") or "").strip()
    pregnancy_status = request.form.get("pregnancy_status")
    notes = request.form.get("notes")

    if name:
        profile.name = name
    profile.relationship = relationship
    profile.age = int(age) if age and age.isdigit() else None
    profile.gender = gender
    profile.weight_kg = float(weight_kg) if weight_kg else None
    profile.pregnancy_status = pregnancy_status if pregnancy_status else None
    profile.notes = notes

    allergies_list = [a.strip() for a in allergies_raw.split(",") if a.strip()] if allergies_raw else []
    conditions_list = [c.strip() for c in conditions_raw.split(",") if c.strip()] if conditions_raw else []
    profile.allergies = allergies_list
    profile.existing_conditions = conditions_list
    if allergies_list:
        _sync_allergy_records(user_id, profile, allergies_list)

    db.session.commit()
    record_audit("PROFILE_UPDATE", "profile", profile.id)
    flash(f"Profile '{profile.name}' updated.", "success")
    return redirect(url_for("profiles.index"))


@profile_bp.route("/<int:profile_id>/delete", methods=["POST"])
@login_required
def delete_profile(profile_id):
    """Delete a non-default profile."""
    user_id = session["user_id"]
    profile = Profile.query.filter_by(id=profile_id, user_id=user_id).first_or_404()

    if profile.is_default:
        flash("The default primary profile cannot be deleted.", "warning")
        return redirect(url_for("profiles.index"))

    if session.get("active_profile_id") == profile.id:
        default_prof = Profile.query.filter_by(user_id=user_id, is_default=True).first()
        session["active_profile_id"] = default_prof.id if default_prof else None

    db.session.delete(profile)
    db.session.commit()
    record_audit("PROFILE_DELETE", "profile", profile_id)
    flash("Profile and associated records deleted.", "info")
    return redirect(url_for("profiles.index"))


@profile_bp.route("/api/list", methods=["GET"])
@login_required
def api_list_profiles():
    """Return JSON list of user's profiles."""
    user_id = session["user_id"]
    profiles = Profile.query.filter_by(user_id=user_id).all()
    return jsonify({
        "profiles": [p.to_dict() for p in profiles],
        "active_profile_id": session.get("active_profile_id"),
    })
