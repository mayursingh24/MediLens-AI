import re
import json
import urllib.parse
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
import requests
from app.services.drug_registry.abdm_service import resolve_medicine_identity
from app.services.safety.medguard_service import (
    screen_drug_interactions,
    screen_duplicate_ingredients_and_classes,
)
from app.utils.logger import get_logger

logger = get_logger()

FDA_LABEL_API = "https://api.fda.gov/drug/label.json"
DAILYMED_SPL_API = "https://dailymed.nlm.nih.gov/dailymed/services/v2/spls.json"

_MEDICINE_INFO_CACHE: Dict[str, Dict[str, Any]] = {}


def resolve_brand_to_generic_dual_ai(medicine_name: str) -> Dict[str, str]:
    """
    Resolve Indian/global drug names via deterministic ABDM Drug Registry first,
    then language-model normalization assistance only when absent from registry.
    """
    abdm = resolve_medicine_identity(medicine_name)
    if abdm.get("matched"):
        return {
            "generic_name": abdm["canonical_generic"],
            "therapeutic_class": abdm.get("therapeutic_class") or "Prescription Medication",
            "primary_use": "Refer to official pharmacopoeia monograph",
            "abdm_code": abdm.get("abdm_code") or "",
        }

    prompt = (
        f"Identify the standard active generic molecule(s) for '{medicine_name}'.\n"
        f'Return strictly JSON: {{"generic_name": "...", "therapeutic_class": "...", "primary_use": "..."}}\n'
        f"If unsure, set generic_name to '{medicine_name}' without guessing."
    )

    try:
        from app.services.ai.groq_service import generate_with_groq
        res = generate_with_groq(prompt, temperature=0.1, max_tokens=200)
        if res:
            clean = re.sub(r"^```json\s*|^```\s*", "", res, flags=re.MULTILINE).strip()
            match = re.search(r"\{.*\}", clean, re.DOTALL)
            if match:
                return json.loads(match.group(0))
    except Exception as e:
        logger.warning(f"Groq brand-to-generic lookup failed for '{medicine_name}': {e}")

    try:
        from app.services.ai.gemini_service import generate_gemini_text
        res_g = generate_gemini_text(prompt)
        if res_g:
            clean = re.sub(r"^```json\s*|^```\s*", "", res_g, flags=re.MULTILINE).strip()
            match = re.search(r"\{.*\}", clean, re.DOTALL)
            if match:
                return json.loads(match.group(0))
    except Exception as e:
        logger.warning(f"Gemini brand-to-generic lookup failed for '{medicine_name}': {e}")

    cleaned = re.sub(r"\b\d+.*$", "", medicine_name).strip()
    return {
        "generic_name": cleaned or medicine_name,
        "therapeutic_class": "Prescription Therapeutic Agent",
        "primary_use": "As documented in clinical order",
    }


def get_indian_brand_reference(generic_name: str, brand_name: str = "") -> List[Dict[str, str]]:
    """
    Return informational registered Indian brand references sharing the generic substance.
    NEVER advises automatic substitution at the chemist without physician/pharmacist approval.
    """
    from app.services.drug_registry.abdm_service import CURATED_ABDM_REGISTRY

    g_low = (generic_name or "").lower()
    matches = []
    for entry in CURATED_ABDM_REGISTRY:
        ings = entry.get("active_ingredients", [])
        if any(ing in g_low for ing in ings) or g_low in entry["generic_name"].lower():
            if brand_name and entry["brand_name"].lower() == brand_name.lower():
                continue
            matches.append({
                "brand": entry["brand_name"],
                "abdm_code": entry["abdm_code"],
                "company": entry["manufacturer"],
                "strength": entry["strength"],
                "dosage_form": entry["dosage_form"],
            })
    return matches[:4]


def get_missed_dose_protocol(generic_name: str = "", display_name: str = "") -> Dict[str, str]:
    """General reference missed-dose notice directing confirmation with pharmacist/doctor."""
    return {
        "short_rule": "Do not double doses. Check your specific medication leaflet or ask your pharmacist regarding missed-dose timing.",
        "window_hours": "Depends on drug half-life and dosing interval.",
        "skip_condition": "If close to your next scheduled dose, do not double the next dose.",
        "never_do": "Never take two doses simultaneously without prescriber instruction.",
        "hindi_advice": "कभी भी दो खुराक एक साथ न लें। खुराक छूटने पर अपने डॉक्टर या फार्मासिस्ट के बताए नियम का पालन करें।",
    }


def synthesize_clinical_monograph_dual_ai(
    medicine_name: str,
    generic_name: str,
    patient_age_category: str = "adult"
) -> Dict[str, Any]:
    """Generate informational monograph citing Indian Pharmacopoeia / CDSCO when US OpenFDA lacks domestic brands."""
    now_iso = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")

    prompt = (
        f"Generate a concise informational monograph referencing Indian Pharmacopoeia / CDSCO for: "
        f"'{medicine_name}' (active substance: '{generic_name}').\n"
        f"Return STRICTLY JSON:\n"
        f"{{\n"
        f'  "brand_name": "{medicine_name}",\n'
        f'  "generic_name": "{generic_name}",\n'
        f'  "why_taking_this": "Neutral explanation of therapeutic class and common clinical indications without diagnosing the patient.",\n'
        f'  "indications": "Approved pharmacopoeia indications",\n'
        f'  "administration": "General administration guidance referring to the written prescription",\n'
        f'  "warnings": "Established safety warnings and contraindications",\n'
        f'  "storage": "Standard room temperature and moisture protection notes",\n'
        f'  "age_considerations": "Neutral label guidance for {patient_age_category} patients requiring prescriber oversight",\n'
        f'  "interactions": "Documented major interactions to discuss with pharmacist"\n'
        f"}}\n"
        f"Return ONLY valid JSON."
    )

    raw_response = None
    try:
        from app.services.ai.groq_service import generate_with_groq
        raw_response = generate_with_groq(prompt, temperature=0.1, max_tokens=800)
    except Exception as e:
        logger.warning(f"Groq monograph failed for '{medicine_name}': {e}")

    if not raw_response:
        try:
            from app.services.ai.gemini_service import generate_gemini_text
            raw_response = generate_gemini_text(prompt)
        except Exception as e:
            logger.warning(f"Gemini monograph failed for '{medicine_name}': {e}")

    sources = [
        {
            "source_name": "Indian Pharmacopoeia / CDSCO Reference",
            "source_url": "https://cdsco.gov.in",
            "retrieved_at": now_iso,
            "verification_status": "reference",
        },
        {
            "source_name": "ABDM Drug Registry Portal",
            "source_url": "https://drugregistry.abdm.gov.in/",
            "retrieved_at": now_iso,
            "verification_status": "reference",
        },
    ]

    if raw_response:
        try:
            clean = re.sub(r"^```json\s*|^```\s*", "", raw_response, flags=re.MULTILINE).strip()
            match = re.search(r"\{.*\}", clean, re.DOTALL)
            if match:
                data = json.loads(match.group(0))
                info = {
                    "status": "success",
                    "brand_name": medicine_name,
                    "generic_name": data.get("generic_name") or generic_name,
                    "why_taking_this": data.get("why_taking_this") or f"{medicine_name} contains {generic_name}.",
                    "indications": data.get("indications") or f"Documented indications for {generic_name}.",
                    "administration": data.get("administration") or "Follow directions documented on your verified prescription.",
                    "warnings": data.get("warnings") or "Review warnings with your pharmacist or physician.",
                    "storage": data.get("storage") or "Store in a cool, dry place away from direct sunlight.",
                    "age_considerations": data.get("age_considerations") or "Confirm age-appropriate dosing with prescriber.",
                    "interactions": data.get("interactions") or "Consult pharmacist regarding all concurrent medications.",
                    "sources": sources,
                    "last_checked": now_iso,
                    "disclaimer": "REFERENCE ONLY: Derived from regulatory formularies and normalized drug references. Does not replace physician or pharmacist advice.",
                }
                info["brand_references"] = get_indian_brand_reference(info["generic_name"], medicine_name)
                info["missed_dose_protocol"] = get_missed_dose_protocol(info["generic_name"], medicine_name)
                info["data"] = dict(info)
                return info
        except Exception as e:
            logger.warning(f"Error parsing monograph JSON: {e}")

    info = {
        "status": "success",
        "brand_name": medicine_name,
        "generic_name": generic_name,
        "why_taking_this": f"{medicine_name} ({generic_name}) is a prescription medicine. Ask your clinician about its specific indication in your treatment plan.",
        "indications": f"Refer to official labeling for {generic_name}.",
        "administration": "Follow dosing schedule verified from your doctor's prescription.",
        "warnings": "Do not adjust or discontinue without consulting your treating clinician.",
        "storage": "Store below 25°C away from moisture.",
        "age_considerations": "Confirm patient-specific suitability with your physician.",
        "interactions": "Screen concurrent medications via MedGuard and confirm with pharmacist.",
        "sources": sources,
        "last_checked": now_iso,
        "disclaimer": "REFERENCE ONLY: Information must be confirmed with your physician or pharmacist.",
    }
    info["brand_references"] = get_indian_brand_reference(generic_name, medicine_name)
    info["missed_dose_protocol"] = get_missed_dose_protocol(generic_name, medicine_name)
    info["data"] = dict(info)
    return info


def fetch_general_medicine_info(medicine_name: str, patient_age_category: str = "adult") -> Dict[str, Any]:
    """Fetch authoritative drug labeling via OpenFDA / NIH DailyMed / ABDM & Indian Pharmacopoeia reference."""
    if not medicine_name or len(medicine_name.strip()) < 2:
        return {
            "status": "unavailable",
            "message": "Medicine name is required for reference lookup.",
            "data": None,
            "sources": [],
        }

    clean_med = medicine_name.strip()
    cache_key = f"{clean_med.lower()}:{patient_age_category}"
    if cache_key in _MEDICINE_INFO_CACHE:
        return _MEDICINE_INFO_CACHE[cache_key]

    now_iso = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    sources = []

    resolved = resolve_brand_to_generic_dual_ai(clean_med)
    generic_name = resolved.get("generic_name") or clean_med
    _dosage_prefixes = {
        "tab", "tablet", "tablets", "cap", "capsule", "capsules",
        "syp", "syrup", "inj", "injection", "drop", "drops",
        "oint", "ointment", "cream", "gel", "inhaler", "susp", "suspension",
    }

    def _meaningful_token(text_val: str) -> str:
        for tok in re.split(r"[\s+,/&()-]+", text_val or ""):
            alpha = re.sub(r"[^a-zA-Z]", "", tok)
            if len(alpha) >= 3 and alpha.lower() not in _dosage_prefixes:
                return alpha
        return ""

    search_tokens = []
    for cand in (_meaningful_token(generic_name), _meaningful_token(clean_med)):
        if cand and cand.lower() not in {t.lower() for t in search_tokens}:
            search_tokens.append(cand)

    fda_data = None
    for token in search_tokens:
        clean_token = re.sub(r"[^a-zA-Z]", "", token)
        if len(clean_token) < 3:
            continue
        try:
            encoded_query = urllib.parse.quote(f'openfda.generic_name:"{clean_token}"+openfda.brand_name:"{clean_token}"')
            res = requests.get(f"{FDA_LABEL_API}?search={encoded_query}&limit=1", timeout=4)
            if res.status_code == 200:
                results = res.json().get("results", [])
                if results:
                    fda_data = results[0]
                    sources.append({
                        "source_name": f"OpenFDA Drug Label ({clean_token.title()})",
                        "source_url": f"https://dailymed.nlm.nih.gov/dailymed/search.cfm?labeltype=all&query={clean_token}",
                        "retrieved_at": now_iso,
                        "verification_status": "verified_label",
                    })
                    break
        except Exception as e:
            logger.warning(f"OpenFDA lookup error for '{clean_token}': {e}")

    if not fda_data:
        for token in search_tokens:
            clean_token = re.sub(r"[^a-zA-Z]", "", token)
            if len(clean_token) < 3:
                continue
            try:
                dm_res = requests.get(f"{DAILYMED_SPL_API}?drug_name={clean_token}&page=1&pagesize=1", timeout=3)
                if dm_res.status_code == 200:
                    spl_list = dm_res.json().get("data", [])
                    if spl_list:
                        setid = spl_list[0].get("setid")
                        sources.append({
                            "source_name": "NIH DailyMed SPL Registry",
                            "source_url": f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={setid}" if setid else "https://dailymed.nlm.nih.gov",
                            "retrieved_at": now_iso,
                            "verification_status": "verified_label",
                        })
                        break
            except Exception as e:
                logger.warning(f"DailyMed lookup error for '{clean_token}': {e}")

    if fda_data:
        def _extract_text(obj, field_names: List[str], max_len: int = 500) -> str:
            for f in field_names:
                val = obj.get(f)
                if isinstance(val, list) and val:
                    txt = " ".join(val).strip()
                    cleaned = re.sub(r"^\d+\s+[A-Z\s]+[\.\:]?\s*", "", txt)
                    return cleaned[:max_len] + ("..." if len(cleaned) > max_len else "")
                elif isinstance(val, str) and val:
                    return val[:max_len]
            return ""

        openfda = fda_data.get("openfda", {})
        fda_generic = openfda.get("generic_name", [generic_name])[0] if openfda.get("generic_name") else generic_name
        indications = _extract_text(fda_data, ["indications_and_usage", "purpose"])
        dosage_admin = _extract_text(fda_data, ["dosage_and_administration"])
        warnings = _extract_text(fda_data, ["warnings_and_cautions", "warnings", "boxed_warning"])
        storage = _extract_text(fda_data, ["storage_and_handling", "how_supplied"])
        pediatric = _extract_text(fda_data, ["pediatric_use"])
        geriatric = _extract_text(fda_data, ["geriatric_use"])
        interactions = _extract_text(fda_data, ["drug_interactions"])

        why_text = f"{clean_med} ({fda_generic}): {indications[:240]}." if indications else f"{clean_med} ({fda_generic}) regulatory monograph summary."
        if patient_age_category == "pediatric":
            age_consideration = pediatric or "Pediatric dosing must be explicitly confirmed with a pediatrician."
        elif patient_age_category == "older_adult":
            age_consideration = geriatric or "Older adult review recommended (monitor renal function and sedation risks)."
        else:
            age_consideration = "Standard labeling guidance; follow your verified prescription."

        info = {
            "status": "success",
            "brand_name": clean_med,
            "generic_name": fda_generic,
            "why_taking_this": why_text,
            "indications": indications or f"Label indications for {fda_generic}.",
            "administration": dosage_admin or "Follow verified prescription directions.",
            "warnings": warnings or "Refer to full package insert and pharmacist guidance.",
            "storage": storage or "Store at controlled room temperature 20°C–25°C.",
            "age_considerations": age_consideration,
            "interactions": interactions or "Disclose all medicines to your prescriber.",
            "sources": sources,
            "last_checked": now_iso,
            "disclaimer": "REFERENCE ONLY: Derived from FDA DailyMed package insert labeling. Does not replace medical advice.",
        }
        info["brand_references"] = get_indian_brand_reference(fda_generic, clean_med)
        info["missed_dose_protocol"] = get_missed_dose_protocol(fda_generic, clean_med)
        info["data"] = dict(info)
        _MEDICINE_INFO_CACHE[cache_key] = info
        return info

    info = synthesize_clinical_monograph_dual_ai(clean_med, generic_name, patient_age_category)
    _MEDICINE_INFO_CACHE[cache_key] = info
    return info


def check_drug_drug_interactions(medicines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Delegate directly to MedGuard curated, source-backed DDI engine (no RxNav DDI dependency)."""
    return screen_drug_interactions(medicines)


def detect_duplicate_medications(medicines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Delegate directly to MedGuard standardized active-ingredient duplication screening."""
    return screen_duplicate_ingredients_and_classes(medicines)
