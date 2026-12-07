from typing import List, Dict, Any
from app.services.safety.medguard_service import (
    SAFETY_REVIEW_DISCLAIMER,
    screen_duplicate_ingredients_and_classes,
    _extract_med_record,
)


SAFETY_DISCLAIMER = SAFETY_REVIEW_DISCLAIMER


def run_prescription_safety_checks(medicines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Baseline clinical safety & documentation completeness audit:
    - Flags unclear handwriting or unconfirmed transcription
    - Flags missing strength, dose, frequency, or duration (never invents defaults)
    - Delegates duplicate active ingredient & therapeutic class checks to ABDM-normalized MedGuard engine
    Never declares a regimen 'safe' or directs patients to stop medicines independently.
    """
    alerts: List[Dict[str, Any]] = []

    for idx, med in enumerate(medicines, start=1):
        rec = _extract_med_record(med)
        if rec.get("is_explicitly_discontinued"):
            continue
        raw_name = rec["name"]
        name_lower = raw_name.lower()
        status = rec["verification_status"]
        h_status = rec["human_verification_status"]

        # 1. Unclear medicine handwriting / unverified transcription
        if status in {"unclear"} or not raw_name or name_lower in {"unclear", "unknown", "illegible", "unclear medicine"}:
            alerts.append({
                "type": "unclear_medicine",
                "severity": "high",
                "medicine_name": raw_name or "Unknown item",
                "message": f"Medicine #{idx} ({raw_name or 'Unreadable'}): Handwriting or name could not be confirmed with certainty. {SAFETY_DISCLAIMER}",
            })
        elif h_status != "transcription_confirmed" and status == "review_required":
            alerts.append({
                "type": "verification_pending",
                "severity": "medium",
                "medicine_name": raw_name,
                "message": f"'{raw_name}': Extraction requires verification against the original prescription before scheduling.",
            })

        # 2. Missing strength
        if not rec["strength"]:
            alerts.append({
                "type": "missing_strength",
                "severity": "medium",
                "medicine_name": raw_name or f"Item #{idx}",
                "message": f"'{raw_name}': Strength (e.g. mg/ml) is not specified on extraction — verification required before scheduling.",
            })

        # 3. Missing frequency
        if not rec["frequency"] or rec["frequency"].lower() in {"unknown", "unspecified"}:
            alerts.append({
                "type": "missing_frequency",
                "severity": "medium",
                "medicine_name": raw_name or f"Item #{idx}",
                "message": f"'{raw_name}': Specific dosing frequency is not documented. Confirm dosing interval with pharmacist or doctor.",
            })

        # 4. Missing dosage
        has_slots = any(
            med.get(s) is not None and float(med.get(s) or 0) > 0
            for s in ("morning", "afternoon", "evening", "night")
        ) if isinstance(med, dict) else any(
            getattr(med, f"effective_{s}", None) is not None and getattr(med, f"effective_{s}", 0) > 0
            for s in ("morning", "afternoon", "evening", "night")
        )
        if not rec["dosage"] and not has_slots:
            alerts.append({
                "type": "missing_dosage",
                "severity": "medium",
                "medicine_name": raw_name or f"Item #{idx}",
                "message": f"'{raw_name}': Per-dose quantity is missing. Software will not guess dosage; verify with prescription.",
            })

        # 5. Missing duration
        if rec["duration_days"] is None or rec["duration_days"] <= 0:
            alerts.append({
                "type": "missing_duration",
                "severity": "low",
                "medicine_name": raw_name or f"Item #{idx}",
                "message": f"'{raw_name}': Treatment duration (days) not explicitly specified. Confirm course duration with prescriber.",
            })

    # 6. Standardized active-ingredient & therapeutic class duplication (replaces fragile name.split()[0] check)
    dup_findings = screen_duplicate_ingredients_and_classes(medicines)
    for dup in dup_findings:
        alerts.append({
            "type": dup.get("type", "potential_duplicate"),
            "severity": dup.get("severity", "high"),
            "medicine_name": ", ".join(dup.get("medicines", [])),
            "message": dup["message"],
            "source": dup.get("source"),
        })

    return alerts
