import json
import re
from flask import Blueprint, render_template, request, session, jsonify
from app.models.medicine import Medicine
from app.models.profile import Profile
from app.models.prescription import Prescription
from app.extensions import db
from app.utils.security import login_required
from app.services.medication.medicine_info_service import fetch_general_medicine_info
from app.services.pricing.price_service import get_estimated_price
from app.services.ai.gemini_service import generate_gemini_text
from app.schemas.medicine_schema import serialize_medicine
from app.utils.logger import get_logger

logger = get_logger()
medicine_bp = Blueprint("medicines", __name__, url_prefix="/medicines")


@medicine_bp.route("/", methods=["GET"])
@login_required
def index():
    """List medicines for current user or selected profile."""
    user_id = session["user_id"]
    active_profile_id = session.get("active_profile_id")
    filter_profile_id = request.args.get("profile_id")

    target_profile_id = int(filter_profile_id) if filter_profile_id and filter_profile_id.isdigit() else active_profile_id

    query = Medicine.query.join(Medicine.prescription).filter(Medicine.prescription.has(user_id=user_id))
    if target_profile_id:
        query = query.filter(Medicine.profile_id == target_profile_id)

    medicines = query.order_by(Medicine.created_at.desc()).all()
    profiles = Profile.query.filter_by(user_id=user_id).all()

    return render_template(
        "medicines/list.html",
        medicines=medicines,
        profiles=profiles,
        active_profile_id=target_profile_id,
    )


@medicine_bp.route("/<int:medicine_id>", methods=["GET"])
@login_required
def details(medicine_id):
    """
    Detailed medicine view:
    1. Documented Physician Prescription Order (no fabricated defaults)
    2. General Reference Pharmacology (OpenFDA / DailyMed / Indian Pharmacopoeia)
    3. Exact Strength & Form PMBI MRP Reference (informational only)
    """
    user_id = session["user_id"]
    medicine = Medicine.query.join(Medicine.prescription).filter(
        Medicine.id == medicine_id,
        Medicine.prescription.has(user_id=user_id),
    ).first_or_404()

    general_info = fetch_general_medicine_info(medicine.display_name)
    pricing_info = get_estimated_price(
        medicine.generic_name or medicine.display_name,
        medicine.display_strength or "",
        dosage_form=medicine.display_form or "",
    )

    return render_template(
        "medicines/details.html",
        medicine=medicine,
        general_info=general_info,
        pricing_info=pricing_info,
    )


@medicine_bp.route("/shopping-list", methods=["GET"])
@login_required
def shopping_list():
    """Medicine purchase & refill checklist."""
    user_id = session["user_id"]
    active_profile_id = session.get("active_profile_id")
    filter_profile_id = request.args.get("profile_id")

    target_profile_id = int(filter_profile_id) if filter_profile_id and filter_profile_id.isdigit() else active_profile_id

    query = Medicine.query.join(Medicine.prescription).filter(
        Medicine.prescription.has(user_id=user_id),
        Medicine.is_in_shopping_list == True,
    )
    if target_profile_id:
        query = query.filter(Medicine.profile_id == target_profile_id)

    medicines = query.order_by(Medicine.is_purchased.asc(), Medicine.created_at.desc()).all()
    profiles = Profile.query.filter_by(user_id=user_id).all()

    return render_template(
        "medicines/list.html",
        medicines=medicines,
        profiles=profiles,
        active_profile_id=target_profile_id,
        is_shopping_list=True,
    )


@medicine_bp.route("/<int:medicine_id>/toggle-purchased", methods=["POST"])
@login_required
def toggle_purchased(medicine_id):
    """Toggle purchased status of a medicine."""
    user_id = session["user_id"]
    medicine = Medicine.query.join(Medicine.prescription).filter(
        Medicine.id == medicine_id,
        Medicine.prescription.has(user_id=user_id),
    ).first_or_404()

    medicine.is_purchased = not medicine.is_purchased
    db.session.commit()
    return jsonify({"status": "success", "is_purchased": medicine.is_purchased})


@medicine_bp.route("/<int:medicine_id>/update-quantity", methods=["POST"])
@login_required
def update_quantity(medicine_id):
    """Update required quantity for a medicine."""
    user_id = session["user_id"]
    medicine = Medicine.query.join(Medicine.prescription).filter(
        Medicine.id == medicine_id,
        Medicine.prescription.has(user_id=user_id),
    ).first_or_404()

    qty = request.form.get("quantity") or (request.get_json() or {}).get("quantity")
    if qty is not None:
        try:
            medicine.quantity = max(1, int(qty))
            db.session.commit()
            return jsonify({"status": "success", "quantity": medicine.quantity})
        except ValueError:
            pass
    return jsonify({"error": "Invalid quantity"}), 400


@medicine_bp.route("/api/<int:medicine_id>", methods=["GET"])
@login_required
def api_get_medicine(medicine_id):
    """Return JSON details of a medicine."""
    user_id = session["user_id"]
    medicine = Medicine.query.join(Medicine.prescription).filter(
        Medicine.id == medicine_id,
        Medicine.prescription.has(user_id=user_id),
    ).first_or_404()
    return jsonify(serialize_medicine(medicine))


@medicine_bp.route("/check-food", methods=["POST"])
@login_required
def check_food_interaction():
    """Check known documented food-drug spacing reference (never fabricates 'safe' if unverified)."""
    user_id = session["user_id"]
    data = request.get_json() or {}
    food_item = (data.get("food_item") or "").strip()
    prescription_id = data.get("prescription_id")

    if not food_item:
        return jsonify({"status": "error", "message": "Enter a food or beverage item to check."}), 400

    target_rx = None
    if prescription_id:
        target_rx = Prescription.query.filter_by(id=prescription_id, user_id=user_id).first()
    if not target_rx:
        target_rx = Prescription.query.filter_by(user_id=user_id).order_by(Prescription.created_at.desc()).first()

    med_list = [f"{m.display_name} ({m.generic_name or m.display_name})" for m in target_rx.medicines] if target_rx else []

    prompt = (
        f"Provide documented clinical pharmacology reference regarding consuming '{food_item}' alongside:\n"
        f"{', '.join(med_list) if med_list else 'General prescription regimen'}\n"
        f"Answer strictly in JSON:\n"
        f'{{"safety_status": "caution" | "strictly_avoid" | "no_known_interaction", "headline": "...", '
        f'"mechanism": "...", "spacing_recommendation": "...", "hindi_summary": "..."}}\n'
        f"Do not fabricate clinical certainty. Return ONLY JSON."
    )

    result = None
    try:
        from app.services.ai.groq_service import generate_with_groq
        raw = generate_with_groq(prompt, system_instruction="Return strictly JSON clinical food interaction notes.", temperature=0.1)
        if raw:
            clean = re.sub(r"^```json\s*|^```\s*", "", raw, flags=re.MULTILINE).strip()
            match = re.search(r"\{.*\}", clean, re.DOTALL)
            if match:
                result = json.loads(match.group(0))
    except Exception as e:
        logger.warning(f"Groq food check failed: {e}")

    if not result:
        raw_g = generate_gemini_text(prompt)
        if raw_g:
            try:
                clean = re.sub(r"^```json\s*|^```\s*", "", raw_g, flags=re.MULTILINE).strip()
                match = re.search(r"\{.*\}", clean, re.DOTALL)
                if match:
                    result = json.loads(match.group(0))
            except Exception:
                pass

    if not result:
        result = {
            "safety_status": "unverified",
            "headline": f"Verification Unavailable for '{food_item}'",
            "mechanism": "External drug-food interaction lookup could not confirm compatibility right now.",
            "spacing_recommendation": "Confirm food timing directly with your pharmacist or prescription instructions.",
            "hindi_summary": "भोजन के साथ दवा की अनुकूलता सुनिश्चित करने के लिए अपने फार्मासिस्ट से सलाह लें।",
        }

    return jsonify({"status": "success", "data": result})
