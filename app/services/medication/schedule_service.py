from datetime import date, timedelta
from typing import List, Dict, Any, Optional, Tuple
from app.models.medicine import Medicine
from app.models.schedule import Schedule
from app.extensions import db
from app.utils.frequency_parser import format_dose_number, parse_frequency_pattern


# Standard circadian slot anchor times (customizable per patient)
DEFAULT_SLOT_TIMES = {
    "morning": "08:00",
    "afternoon": "13:00",
    "evening": "18:00",
    "night": "21:00",
}


def check_medicine_schedule_eligibility(medicine: Medicine) -> Tuple[bool, List[str]]:
    """
    Verification Gate (Problem 01 & 02):
    Enforces that schedule reminders are NEVER generated for:
    - Unverified AI/OCR extractions (human transcription confirmation required)
    - Explicitly discontinued medicines
    - Clinician-escalated items
    - Medicines with missing/unclear name, strength, dose quantity, frequency, or duration.
    """
    reasons: List[str] = []

    if not getattr(medicine, "is_user_verified", False) or getattr(medicine, "human_verification_status", "") != "transcription_confirmed":
        reasons.append("Human verification confirmation is required before schedule activation.")

    if getattr(medicine, "is_explicitly_discontinued", False):
        reasons.append("Medication was explicitly marked discontinued.")

    if getattr(medicine, "human_verification_status", "") == "escalated_to_clinician":
        reasons.append("Flagged for physician or pharmacist clarification.")

    disp_name = (medicine.display_name or "").strip()
    if not disp_name or disp_name.lower() in {"unclear", "unknown", "illegible", "unclear medicine"}:
        reasons.append("Medicine name is unclear or unverified.")

    if not medicine.display_strength:
        reasons.append("Medicine strength is unspecified.")

    slots = (
        getattr(medicine, "effective_morning", medicine.morning),
        getattr(medicine, "effective_afternoon", medicine.afternoon),
        getattr(medicine, "effective_evening", medicine.evening),
        getattr(medicine, "effective_night", medicine.night),
    )
    has_numeric_slots = any(s is not None and s > 0 for s in slots)
    if not medicine.display_dosage and not has_slots_or_valid_freq(medicine):
        reasons.append("Per-dose amount is unspecified.")

    if not medicine.display_frequency and not has_numeric_slots:
        reasons.append("Dosing frequency is unspecified.")

    if not medicine.display_duration_days or medicine.display_duration_days <= 0:
        reasons.append("Treatment duration (days) is unspecified.")

    return (len(reasons) == 0), reasons


def has_slots_or_valid_freq(medicine: Medicine) -> bool:
    slots = (
        getattr(medicine, "effective_morning", medicine.morning),
        getattr(medicine, "effective_afternoon", medicine.afternoon),
        getattr(medicine, "effective_evening", medicine.evening),
        getattr(medicine, "effective_night", medicine.night),
    )
    return any(s is not None and s > 0 for s in slots)


def generate_schedules_for_medicine(
    medicine: Medicine,
    user_id: int,
    custom_times: Optional[Dict[str, str]] = None,
    start_date: Optional[date] = None
) -> List[Schedule]:
    """
    Build timed Schedule objects ONLY from explicit numeric slots or unambiguous frequency notation.
    Never invents a default morning schedule when frequency/slots are missing.
    """
    schedules: List[Schedule] = []
    slot_times = DEFAULT_SLOT_TIMES.copy()
    if custom_times:
        slot_times.update(custom_times)

    effective_start = start_date or date.today()
    duration = medicine.display_duration_days
    effective_end = (effective_start + timedelta(days=duration - 1)) if duration and duration > 0 else None

    slots = [
        ("morning", medicine.verified_morning if (medicine.is_user_verified and medicine.verified_morning is not None) else medicine.morning),
        ("afternoon", medicine.verified_afternoon if (medicine.is_user_verified and medicine.verified_afternoon is not None) else medicine.afternoon),
        ("evening", medicine.verified_evening if (medicine.is_user_verified and medicine.verified_evening is not None) else medicine.evening),
        ("night", medicine.verified_night if (medicine.is_user_verified and medicine.verified_night is not None) else medicine.night),
    ]

    form_label = medicine.display_form or medicine.display_dosage or "dose"
    food = medicine.display_food_instruction

    has_specific_slots = False
    for slot_name, dose in slots:
        if dose is not None and dose > 0:
            has_specific_slots = True
            dose_str = f"{format_dose_number(dose)} {medicine.display_form or 'unit'}"
            schedules.append(Schedule(
                medicine_id=medicine.id,
                prescription_id=medicine.prescription_id,
                profile_id=medicine.profile_id,
                user_id=user_id,
                time_slot=slot_name,
                reminder_time=slot_times.get(slot_name, "08:00"),
                dose_amount=dose_str,
                food_instruction=food,
                start_date=effective_start,
                end_date=effective_end,
                is_active=True,
            ))

    # Only parse frequency if frequency explicitly indicates known unambiguous daily dosing schedule
    if not has_specific_slots and medicine.display_frequency:
        parsed = parse_frequency_pattern(medicine.display_frequency)
        if parsed:
            parsed_slots, is_numeric_pattern = parsed
            slot_names = ("morning", "afternoon", "evening", "night")
            for s_name, dose in zip(slot_names, parsed_slots):
                if dose > 0:
                    if is_numeric_pattern and not medicine.display_dosage:
                        dose_text = f"{format_dose_number(dose)} {medicine.display_form or 'unit'}"
                    else:
                        dose_text = medicine.display_dosage or f"Verified {form_label}"
                    schedules.append(Schedule(
                        medicine_id=medicine.id,
                        prescription_id=medicine.prescription_id,
                        profile_id=medicine.profile_id,
                        user_id=user_id,
                        time_slot=s_name,
                        reminder_time=slot_times.get(s_name, "08:00"),
                        dose_amount=dose_text,
                        food_instruction=food,
                        start_date=effective_start,
                        end_date=effective_end,
                        is_active=True,
                    ))

    return schedules


def save_schedules_for_prescription(
    prescription,
    user_id: int,
    custom_times: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Enforce the Verification Gate across a prescription:
    Removes existing schedules for the prescription, then creates schedules ONLY for medicines
    that pass `check_medicine_schedule_eligibility()`. Blocked medicines store their reason cleanly.
    """
    Schedule.query.filter_by(prescription_id=prescription.id).delete()

    created: List[Schedule] = []
    blocked: List[Dict[str, Any]] = []

    for med in prescription.medicines:
        eligible, reasons = check_medicine_schedule_eligibility(med)
        if not eligible:
            med.schedule_blocked_reason = "; ".join(reasons)
            blocked.append({
                "medicine_id": med.id,
                "name": med.display_name,
                "reasons": reasons,
            })
            continue

        med.schedule_blocked_reason = None
        med_scheds = generate_schedules_for_medicine(med, user_id=user_id, custom_times=custom_times)
        if not med_scheds:
            med.schedule_blocked_reason = "No explicit dosing time slots could be resolved."
            blocked.append({
                "medicine_id": med.id,
                "name": med.display_name,
                "reasons": [med.schedule_blocked_reason],
            })
            continue

        for s in med_scheds:
            db.session.add(s)
            created.append(s)

    db.session.commit()
    return {"created": created, "blocked": blocked}
