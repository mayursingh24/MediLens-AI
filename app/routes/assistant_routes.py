import re
from datetime import datetime
from flask import Blueprint, render_template, request, session, jsonify
from app.models.prescription import Prescription
from app.models.schedule import Schedule
from app.utils.security import login_required, rate_limit
from app.services.voice.voice_service import (
    format_voice_next_dose,
    format_voice_tonight_schedule,
)
from app.services.ai.gemini_service import generate_gemini_text
from app.utils.logger import get_logger

logger = get_logger()
assistant_bp = Blueprint("assistant", __name__, url_prefix="/assistant")

MEDICATION_CHANGE_SAFETY_RESPONSE = (
    "MediLens explains your documented prescriptions and verified schedules, but medication or dosage changes must be "
    "confirmed directly with your prescribing doctor or pharmacist."
)


@assistant_bp.route("/", methods=["GET"])
@login_required
def chat():
    """Render secondary Document Explainer assistant (demoted from core diagnostic framing)."""
    user_id = session["user_id"]
    active_profile_id = session.get("active_profile_id")

    query = Prescription.query.filter_by(user_id=user_id)
    if active_profile_id:
        query = query.filter_by(profile_id=active_profile_id)

    prescriptions = query.order_by(Prescription.created_at.desc()).all()
    user_lang = session.get("preferred_language", "en")

    return render_template(
        "assistant/chat.html",
        prescriptions=prescriptions,
        preferred_language=user_lang,
    )


@assistant_bp.route("/ask", methods=["POST"])
@login_required
@rate_limit(limit_count=20, per_seconds=60)
def ask():
    """Answer document comprehension & verified schedule questions strictly from saved records."""
    user_id = session["user_id"]
    data = request.get_json() or {}
    question = (data.get("question") or "").strip()
    prescription_id = data.get("prescription_id")
    language = (data.get("language") or session.get("preferred_language") or "en").lower()

    if not question:
        return jsonify({"error": "Question cannot be empty."}), 400

    q_lower = question.lower()

    change_triggers = [
        "stop taking my", "stop this medicine", "can i stop", "change my dose", "change dosage",
        "increase my dose", "decrease my dose", "can i take double", "can i take more",
        "prescribe me a", "write me a prescription", "give me alternative medicine", "diagnose",
    ]
    if any(trigger in q_lower for trigger in change_triggers):
        return jsonify({
            "response": MEDICATION_CHANGE_SAFETY_RESPONSE,
            "voice_text": (
                "दवा में कोई भी बदलाव करने या लक्षण की जांच के लिए अपने डॉक्टर या फार्मासिस्ट से सलाह लें।"
                if language == "hi"
                else MEDICATION_CHANGE_SAFETY_RESPONSE
            ),
            "safety_warning": True,
        })

    target_prescription = None
    if prescription_id:
        target_prescription = Prescription.query.filter_by(id=prescription_id, user_id=user_id).first()
    if not target_prescription:
        target_prescription = Prescription.query.filter_by(user_id=user_id).order_by(Prescription.created_at.desc()).first()

    schedules = Schedule.query.filter_by(user_id=user_id, is_active=True).order_by(Schedule.reminder_time.asc()).all()

    if "next medicine" in q_lower or "next dose" in q_lower or "agli dawai" in q_lower or "अगली दवा" in q_lower:
        now_time_str = datetime.now().strftime("%H:%M")
        next_sched = next((s for s in schedules if s.reminder_time >= now_time_str), None)
        if not next_sched and schedules:
            next_sched = schedules[0]

        sched_dict = next_sched.to_dict() if next_sched else None
        voice_str = format_voice_next_dose(sched_dict, language=language)
        return jsonify({
            "response": voice_str,
            "voice_text": re.sub(r"[*#_`]", "", voice_str),
            "safety_warning": False,
        })

    if "tonight" in q_lower or "night" in q_lower or "aaj raat" in q_lower or "आज रात" in q_lower:
        night_scheds = [s.to_dict() for s in schedules if s.time_slot in {"night", "evening"} or s.reminder_time >= "19:00"]
        voice_str = format_voice_tonight_schedule(night_scheds, language=language)
        return jsonify({
            "response": voice_str,
            "voice_text": re.sub(r"[*#_`]", "", voice_str),
            "safety_warning": False,
        })

    med_details = []
    prescription_info_str = "No document currently selected."
    safety_summary_str = "None recorded."
    if target_prescription:
        for m in target_prescription.medicines:
            if m.is_explicitly_discontinued:
                med_details.append(
                    f"- {m.display_name} ({m.display_strength or 'Strength unspecified'}): "
                    f"EXPLICITLY DISCONTINUED / STOP ORDER ({m.special_instruction or 'Marked STOP on document'}). "
                    f"Do NOT tell the patient to start or verify a schedule for this stopped drug unless re-prescribed."
                )
            else:
                med_details.append(
                    f"- {m.display_name} ({m.display_strength or 'Not specified — verification required'}) "
                    f"[Verification: {m.human_verification_status}]: "
                    f"Purpose: {m.why_taking_this or 'Not listed'}, "
                    f"Dose: {m.display_dosage or 'Not specified'}, "
                    f"Frequency: {m.display_frequency or 'Not specified'}, "
                    f"Meal Timing: {m.display_food_instruction or 'Not specified'}, "
                    f"Duration: {f'{m.display_duration_days} days' if m.display_duration_days else 'Not specified'}"
                    + (f", Note: {m.special_instruction}" if m.special_instruction else "")
                    + "."
                )
        prescription_info_str = (
            f"Patient: {target_prescription.patient_name or 'Patient'}\n"
            f"Prescriber: Dr. {target_prescription.doctor_name or 'Not specified'}\n"
            f"Date: {target_prescription.prescription_date or 'Not specified'}\n"
            f"Medicines:\n" + ("\n".join(med_details) if med_details else "None extracted.")
        )

        cs = target_prescription.clinical_safety or {}
        alert_lines = []
        for inter in cs.get("interactions", []):
            alert_lines.append(f"- DDI ({inter.get('severity')}): {inter.get('drug_a')} + {inter.get('drug_b')} — {inter.get('mechanism')}")
        for dup in cs.get("duplicates", []):
            alert_lines.append(f"- Duplicate: {dup.get('message')}")
        p_ctx = cs.get("patient_context") or {}
        for pa in (p_ctx.get("clinical_alerts", []) if isinstance(p_ctx, dict) else []):
            if isinstance(pa, dict):
                alert_lines.append(f"- Patient/Allergy Alert: {pa.get('message')}")
        if alert_lines:
            safety_summary_str = "\n".join(alert_lines)

    schedule_details = [
        f"- {s.medicine_name}: {s.time_slot} at {s.reminder_time} ({s.dose_amount})"
        for s in schedules[:8]
    ]
    schedule_info_str = "\n".join(schedule_details) if schedule_details else "No verified schedules currently active."

    lang_instruction = "Respond in clear English."
    if language == "hi" or any("\u0900" <= c <= "\u097f" for c in question):
        lang_instruction = "Respond in simple, clear Hindi (Devanagari script)."
    elif language == "hinglish":
        lang_instruction = "Respond in clear conversational Hinglish."

    prompt = (
        f"You are a Medication Document Explainer for MediLens AI 2.0.\n"
        f"STRICT RULES:\n"
        f"1. Explain ONLY what is documented in the database records below.\n"
        f"2. If a medicine is marked EXPLICITLY DISCONTINUED / STOP ORDER, state clearly that it is STOPPED on the document — never tell the user to start it or treat its omitted duration as missing instructions.\n"
        f"3. For active medicines, if a field is 'Not specified', explicitly state it was not written and needs pharmacist/doctor confirmation — NEVER invent defaults.\n"
        f"4. Highlight any Safety Alerts listed below clearly so the user discusses them with their doctor/pharmacist.\n"
        f"5. NEVER diagnose symptoms, triage emergencies, or advise changing/stopping doses yourself.\n\n"
        f"DOCUMENT RECORD:\n{prescription_info_str}\n\n"
        f"MEDGUARD SAFETY ALERTS:\n{safety_summary_str}\n\n"
        f"VERIFIED SCHEDULES:\n{schedule_info_str}\n\n"
        f"USER QUESTION: \"{question}\"\n"
        f"LANGUAGE: {lang_instruction}"
    )

    answer_text = None
    try:
        from app.services.ai.groq_service import generate_with_groq
        answer_text = generate_with_groq(prompt=prompt, system_instruction="Explain documented prescription details accurately without diagnosing.")
    except Exception as e:
        logger.warning(f"Groq assistant error: {e}")

    if not answer_text:
        answer_text = generate_gemini_text(
            prompt=prompt,
            system_instruction="Explain documented prescription details accurately without diagnosing.",
        )

    if answer_text:
        speech_clean = re.sub(r"[*#_`|]+", " ", answer_text)
        speech_clean = re.sub(r"\s{2,}", " ", speech_clean).strip()[:300]
        return jsonify({"response": answer_text, "voice_text": speech_clean, "safety_warning": False})

    fallback_resp = (
        f"Saved record for {target_prescription.patient_name or 'Patient'}: "
        + ", ".join(m.display_name for m in target_prescription.medicines)
        if target_prescription
        else "Upload and verify a prescription or discharge summary to view explained medication details."
    )
    return jsonify({"response": fallback_resp, "voice_text": fallback_resp, "safety_warning": False})


@assistant_bp.route("/triage", methods=["POST"])
@login_required
def triage_symptom():
    """
    AI symptom diagnosis/triage disabled per clinical safety governance.
    Returns explicit escalation notice rather than LLM medical triage.
    """
    return jsonify({
        "status": "disabled",
        "message": (
            "Automated AI symptom triage is disabled in MediLens AI 2.0. "
            "If you experience any adverse drug reaction, rash, swelling, chest pain, or severe symptoms, "
            "contact your treating physician or call emergency services (108 / 112) immediately."
        ),
    }), 410
