import json
import re
from typing import Dict, Any, List, Optional
from app.utils.logger import get_logger

logger = get_logger()


def extract_json_block(text: str) -> str:
    """Extract raw JSON content from markdown code fences or raw text."""
    if not text:
        return ""

    text = text.strip()

    pattern = r"```(?:json)?\s*([\s\S]*?)\s*```"
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        return match.group(1).strip()

    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        return text[first_brace : last_brace + 1]

    return text


def clean_potential_json_syntax(raw: str) -> str:
    """Clean minor JSON syntax issues like trailing commas before brackets."""
    return re.sub(r",\s*([\]}])", r"\1", raw)


def _clean_optional_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in {"null", "none", "n/a", "unspecified", "unknown", "not specified"}:
        return None
    return s


def _to_float_or_none(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def _to_int_or_none(v: Any) -> Optional[int]:
    if v is None or v == "":
        return None
    try:
        num = int(float(v))
        return num if num > 0 else None
    except (ValueError, TypeError):
        return None


def _parse_explicit_slots_from_frequency(freq_str: Optional[str]) -> Optional[tuple]:
    """
    Parse explicit, unambiguous Indian / Latin circadian notations (1-0-1, BD, TDS, HS, etc.)
    ONLY when clearly present. Returns None if frequency is absent or ambiguous — NEVER invents 1-0-0.
    """
    if not freq_str:
        return None
    f_clean = freq_str.lower().strip()

    # Exact hyphenated numeric pattern like 1-0-1 or 1-1-1 or 0-0-1 or 1-0-0 or 1-1-1-1
    dash_match = re.search(r"\b(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)(?:\s*-\s*(\d+(?:\.\d+)?))?\b", f_clean)
    if dash_match:
        m = float(dash_match.group(1))
        a = float(dash_match.group(2))
        if dash_match.group(4) is not None:
            e = float(dash_match.group(3))
            n = float(dash_match.group(4))
        else:
            e = 0.0
            n = float(dash_match.group(3))
        return (m, a, e, n)

    if re.search(r"\b(?:bd|bid|twice daily|twice a day|2 times)\b", f_clean):
        return (1.0, 0.0, 0.0, 1.0)
    if re.search(r"\b(?:tds|tid|thrice daily|3 times)\b", f_clean):
        return (1.0, 1.0, 0.0, 1.0)
    if re.search(r"\b(?:qid|4 times)\b", f_clean):
        return (1.0, 1.0, 1.0, 1.0)
    if re.search(r"\b(?:hs|at bedtime|bedtime|night only)\b", f_clean):
        return (0.0, 0.0, 0.0, 1.0)
    if re.search(r"\b(?:od|once daily|once a day)\b", f_clean):
        return (1.0, 0.0, 0.0, 0.0)
    return None


def parse_and_validate_gemini_prescription(raw_response: str) -> Dict[str, Any]:
    """
    Strictly parse and validate Gemini prescription/discharge JSON output.
    Safety Rule (Problem 02): Missing attributes remain None (SQL NULL) — NEVER invents
    5-day courses, 1-tablet doses, synthetic frequencies, or guessed food instructions.
    """
    if not raw_response or not raw_response.strip():
        raise ValueError("Empty response received from Gemini.")

    extracted_str = extract_json_block(raw_response)

    try:
        data = json.loads(extracted_str)
    except json.JSONDecodeError:
        try:
            cleaned = clean_potential_json_syntax(extracted_str)
            data = json.loads(cleaned)
        except Exception as e:
            logger.error(f"JSON decode failure on Gemini response: {e}. Raw: {raw_response[:300]}")
            raise ValueError(f"Failed to parse structured JSON from AI output: {str(e)}")

    if not isinstance(data, dict):
        raise ValueError("Invalid format: Root output must be a JSON object.")

    normalized = {
        "patient_name": str(data.get("patient_name") or "").strip(),
        "doctor_name": str(data.get("doctor_name") or "").strip(),
        "prescription_date": str(data.get("prescription_date") or "").strip(),
        "document_type": _clean_optional_str(data.get("document_type")) or "outpatient_prescription",
        "facility_name": _clean_optional_str(data.get("facility_name")),
        "medicines": [],
        "general_instructions": [],
        "unclear_items": [],
    }

    raw_medicines = data.get("medicines")
    if isinstance(raw_medicines, list):
        for med in raw_medicines:
            if not isinstance(med, dict):
                continue

            name = str(med.get("name") or "").strip()
            strength = _clean_optional_str(med.get("strength"))
            form = _clean_optional_str(med.get("form"))
            dosage = _clean_optional_str(med.get("dosage"))
            freq_str = _clean_optional_str(med.get("frequency"))
            dur_days = _to_int_or_none(med.get("duration_days"))
            food_inst = _clean_optional_str(med.get("food_instruction"))
            special_inst = _clean_optional_str(med.get("special_instruction"))
            raw_line = _clean_optional_str(med.get("raw_source_line"))

            # Explicit discontinuation status (for discharge summaries stating STOP / D/C)
            is_discontinued = bool(med.get("is_explicitly_discontinued", False))
            if not is_discontinued and special_inst:
                if re.search(r"\b(?:stop|discontinue|discontinued|hold|omit|d/c)\b", special_inst.lower()):
                    is_discontinued = True

            # Parse explicit slots ONLY if documented
            m_val = _to_float_or_none(med.get("morning"))
            a_val = _to_float_or_none(med.get("afternoon"))
            e_val = _to_float_or_none(med.get("evening"))
            n_val = _to_float_or_none(med.get("night"))

            if m_val is None and a_val is None and e_val is None and n_val is None and freq_str:
                inferred_slots = _parse_explicit_slots_from_frequency(freq_str)
                if inferred_slots:
                    m_val, a_val, e_val, n_val = inferred_slots

            # Extract explicit duration only if explicitly written in text (e.g. "x 7 days", "5/7")
            if dur_days is None and (freq_str or special_inst):
                dur_text = f"{freq_str or ''} {special_inst or ''}".lower()
                dur_match = re.search(r"\b(\d+)\s*(?:days?|d)\b", dur_text)
                if dur_match:
                    candidate = int(dur_match.group(1))
                    dur_days = candidate if candidate > 0 else None
                else:
                    slash_match = re.search(r"\b(\d+)\s*/\s*7\b", dur_text)
                    if slash_match:
                        candidate = int(slash_match.group(1))
                        dur_days = candidate if candidate > 0 else None

            # Parse AI extraction confidence without artificial inflation
            raw_conf = med.get("confidence", 0)
            try:
                confidence = float(raw_conf)
                if 0.0 <= confidence <= 1.0:
                    confidence = confidence * 100.0
                elif confidence > 100.0 or confidence < 0.0:
                    confidence = 0.0
            except (ValueError, TypeError):
                confidence = 0.0

            raw_breakdown = med.get("confidence_breakdown")
            if isinstance(raw_breakdown, dict):
                def _pct(val):
                    try:
                        return max(0, min(100, int(float(val)))) if val is not None else 0
                    except (ValueError, TypeError):
                        return 0

                c_breakdown = {
                    "medicine": _pct(raw_breakdown.get("medicine")) if name else 0,
                    "strength": _pct(raw_breakdown.get("strength")) if strength else 0,
                    "dose": _pct(raw_breakdown.get("dose")) if (dosage or any(x and x > 0 for x in (m_val, a_val, e_val, n_val))) else 0,
                    "frequency": _pct(raw_breakdown.get("frequency")) if freq_str else 0,
                    "duration": _pct(raw_breakdown.get("duration")) if dur_days else 0,
                }
            else:
                c_int = int(confidence)
                c_breakdown = {
                    "medicine": c_int if name else 0,
                    "strength": c_int if strength else 0,
                    "dose": c_int if (dosage or any(x and x > 0 for x in (m_val, a_val, e_val, n_val))) else 0,
                    "frequency": c_int if freq_str else 0,
                    "duration": c_int if dur_days else 0,
                }

            # Verification Status from extraction is NEVER human-verified
            raw_v_status = str(med.get("verification_status") or "review_required").strip().lower()
            name_missing_or_vague = not name or name.lower() in {"unclear", "unknown", "illegible", "unclear medicine"}
            has_missing_core = name_missing_or_vague or not strength or not freq_str or not dur_days or not (
                dosage or any(x and x > 0 for x in (m_val, a_val, e_val, n_val))
            )

            if name_missing_or_vague or raw_v_status == "unclear":
                verification_status = "unclear"
            elif has_missing_core or any(score < 75 for score in c_breakdown.values()) or confidence < 75:
                verification_status = "review_required"
            else:
                # Even high-confidence extraction stays pending human review until confirmed
                verification_status = "review_required"

            why_taking = _clean_optional_str(med.get("why_taking_this"))

            normalized_med = {
                "name": name or "Unclear Medicine",
                "brand_name": _clean_optional_str(med.get("brand_name")) or name,
                "generic_name": _clean_optional_str(med.get("generic_name")),
                "strength": strength,
                "form": form,
                "dosage": dosage,
                "frequency": freq_str,
                "morning": m_val,
                "afternoon": a_val,
                "evening": e_val,
                "night": n_val,
                "duration_days": dur_days,
                "food_instruction": food_inst,
                "special_instruction": special_inst,
                "raw_source_line": raw_line,
                "is_explicitly_discontinued": is_discontinued,
                "quantity": _to_int_or_none(med.get("quantity")),
                "confidence": round(confidence, 1),
                "confidence_breakdown": c_breakdown,
                "why_taking_this": why_taking,
                "verification_status": verification_status,
                "ocr_agreement_status": "pending",
                "human_verification_status": "pending_review",
                "source_page": _to_int_or_none(med.get("source_page")) or 1,
            }
            normalized["medicines"].append(normalized_med)

    raw_instructions = data.get("general_instructions")
    if isinstance(raw_instructions, list):
        normalized["general_instructions"] = [str(item).strip() for item in raw_instructions if item]

    raw_unclear = data.get("unclear_items")
    if isinstance(raw_unclear, list):
        normalized["unclear_items"] = [str(item).strip() for item in raw_unclear if item]

    return normalized


def extract_first_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Safely decode the first complete JSON object from an LLM response, ignoring trailing prose."""
    if not raw_text:
        return None
    cleaned = re.sub(r"^```json\s*|^```\s*|```$", "", raw_text.strip(), flags=re.IGNORECASE | re.MULTILINE).strip()
    start = cleaned.find("{")
    if start == -1:
        return None
    decoder = json.JSONDecoder()
    try:
        obj, _ = decoder.raw_decode(cleaned, start)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None
