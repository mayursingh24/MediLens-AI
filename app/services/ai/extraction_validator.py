import difflib
import re
from typing import Dict, Any, Tuple


def calculate_similarity(a: str, b: str) -> float:
    """Calculate string similarity ratio between 0.0 and 1.0."""
    if not a or not b:
        return 0.0
    a_norm = re.sub(r"[^a-zA-Z0-9]", "", a.lower())
    b_norm = re.sub(r"[^a-zA-Z0-9]", "", b.lower())
    if not a_norm or not b_norm:
        return 0.0
    return difflib.SequenceMatcher(None, a_norm, b_norm).ratio()


def find_best_ocr_match(target_text: str, ocr_text: str) -> Tuple[str, float]:
    """Find the snippet in raw OCR text that most closely matches the target medicine or strength."""
    if not target_text or not ocr_text:
        return "", 0.0

    target_words = target_text.strip().split()
    ocr_words = ocr_text.strip().split()

    if not ocr_words:
        return "", 0.0

    window_size = max(1, len(target_words))
    best_match_phrase = ""
    best_score = 0.0

    for i in range(len(ocr_words) - window_size + 1):
        window = " ".join(ocr_words[i : i + window_size])
        sim = calculate_similarity(target_text, window)
        if sim > best_score:
            best_score = sim
            best_match_phrase = window

    if len(target_words) > 1:
        first_word = target_words[0]
        for w in ocr_words:
            sim = calculate_similarity(first_word, w)
            if sim * 0.9 > best_score:
                best_score = sim * 0.9
                best_match_phrase = w

    return best_match_phrase, best_score


def cross_validate_medicine(
    medicine: Dict[str, Any],
    raw_ocr_text: str,
    ocr_quality: str = "fair"
) -> Dict[str, Any]:
    """
    Cross-validate multimodal extraction against raw Tesseract OCR text.
    Safety Rule (Problem 04):
    - Machine agreement ('ocr_matched' / 'ocr_partial' / 'ocr_mismatch' / 'ocr_unavailable')
      is strictly separated from Human Verification ('pending_review' / 'transcription_confirmed').
    - Never inflates confidence to 90% or sets 'verified' / 'human_verified' from OCR similarity.
    """
    med_name = (medicine.get("name") or "").strip()
    strength = (medicine.get("strength") or "").strip()
    dosage = (medicine.get("dosage") or "").strip()
    frequency = (medicine.get("frequency") or "").strip()
    duration = medicine.get("duration_days")
    original_conf = float(medicine.get("confidence") or 0.0)

    matched_ocr_snippet, match_score = find_best_ocr_match(med_name, raw_ocr_text)

    # Check if numeric strength appears in OCR text
    strength_confirmed = False
    strength_numbers = re.findall(r"\d+", strength)
    if strength_numbers and raw_ocr_text:
        for num in strength_numbers:
            if re.search(rf"\b{num}(?:\s*(?:mg|mcg|g|ml|iu|%))?", raw_ocr_text, re.IGNORECASE):
                strength_confirmed = True
                break

    # Adjust per-field extraction clarity honestly without inflating missing fields
    breakdown = dict(medicine.get("confidence_breakdown") or {})
    if not strength:
        breakdown["strength"] = 0
    elif not strength_confirmed and raw_ocr_text:
        breakdown["strength"] = min(int(breakdown.get("strength") or 65), 65)

    has_any_slot = any(
        medicine.get(slot) is not None and float(medicine.get(slot) or 0) > 0
        for slot in ("morning", "afternoon", "evening", "night")
    )
    if not dosage and not has_any_slot:
        breakdown["dose"] = 0
    if not frequency:
        breakdown["frequency"] = 0
    if not duration:
        breakdown["duration"] = 0

    name_is_vague = not med_name or med_name.lower() in {"unclear", "unknown", "illegible", "unclear medicine", "medicine"}

    conflict_notes = []
    ocr_agreement_status = "ocr_unavailable"
    extraction_status = "review_required"

    if name_is_vague or medicine.get("verification_status") == "unclear":
        extraction_status = "unclear"
        ocr_agreement_status = "ocr_mismatch"
        calculated_confidence = min(original_conf, 35.0)
        breakdown["medicine"] = min(int(breakdown.get("medicine") or 30), 35)
        conflict_notes.append(
            "Unclear medicine name: transcription could not identify drug reliably. Escalate to prescriber or pharmacist."
        )
    elif not raw_ocr_text:
        ocr_agreement_status = "ocr_unavailable"
        extraction_status = "review_required"
        calculated_confidence = min(original_conf or 60.0, 68.0)
        conflict_notes.append(
            "Raw OCR text unavailable; extracted via vision model only. Human transcription check required."
        )
    elif match_score >= 0.80:
        if strength_confirmed or not strength_numbers:
            ocr_agreement_status = "ocr_matched"
            # Preserve honest vision confidence without boosting to synthetic 90%+
            calculated_confidence = min(original_conf if original_conf > 0 else 78.0, 88.0)
            missing_list = [k for k in ("strength", "dose", "frequency", "duration") if not breakdown.get(k)]
            if missing_list:
                extraction_status = "review_required"
                conflict_notes.append(
                    f"OCR matched name ('{matched_ocr_snippet}', {int(match_score*100)}%), "
                    f"but missing/incomplete fields ({', '.join(missing_list)}) require human confirmation."
                )
            else:
                # Distinct machine-agreement state — NEVER marks as human_verified!
                extraction_status = "ocr_matched"
                conflict_notes.append(
                    f"OCR matched ({int(match_score*100)}% similarity to '{matched_ocr_snippet}'). Awaiting human confirmation against original document."
                )
        else:
            ocr_agreement_status = "ocr_partial"
            extraction_status = "review_required"
            calculated_confidence = min(original_conf if original_conf > 0 else 70.0, 74.0)
            conflict_notes.append(
                f"OCR matched name ('{matched_ocr_snippet}') but numeric strength '{strength}' was not confirmed in OCR. Verification required."
            )
    elif match_score >= 0.50:
        ocr_agreement_status = "ocr_partial"
        extraction_status = "review_required"
        calculated_confidence = min(original_conf if original_conf > 0 else 65.0, 68.0)
        conflict_notes.append(
            f"Partial OCR match ({int(match_score*100)}%): OCR '{matched_ocr_snippet}' differs from '{med_name}'. Verification recommended."
        )
    else:
        ocr_agreement_status = "ocr_mismatch"
        extraction_status = "review_required"
        calculated_confidence = min(original_conf if original_conf > 0 else 55.0, 60.0 if ocr_quality != "poor" else 55.0)
        conflict_notes.append(
            "Verification Required: OCR and vision outputs diverged or OCR text was absent. Do not rely on extraction without checking original image."
        )

    medicine["confidence"] = round(calculated_confidence, 1)
    medicine["confidence_breakdown"] = breakdown
    medicine["ocr_agreement_status"] = ocr_agreement_status
    medicine["verification_status"] = extraction_status
    medicine["human_verification_status"] = "pending_review"
    medicine["ocr_extracted_text"] = matched_ocr_snippet or "Not located in OCR text"
    medicine["gemini_extracted_text"] = f"{med_name} {strength}".strip()
    medicine["conflict_details"] = " | ".join(conflict_notes)

    return medicine


def cross_validate_prescription(prescription_data: Dict[str, Any], raw_ocr_text: str, ocr_quality: str) -> Dict[str, Any]:
    """Validate all medicines in prescription against raw OCR; human confirmation always remains pending."""
    medicines = prescription_data.get("medicines", [])
    has_unclear = False

    for med in medicines:
        cross_validate_medicine(med, raw_ocr_text, ocr_quality)
        if med.get("verification_status") in {"review_required", "unclear", "ocr_matched"}:
            has_unclear = True

    prescription_data["has_unclear_fields"] = has_unclear or len(medicines) == 0
    return prescription_data
