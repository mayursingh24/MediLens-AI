from typing import Dict, Any, List, Optional
from app.services.safety.medguard_service import (
    screen_allergies,
    _extract_med_record,
)
from app.utils.logger import get_logger

logger = get_logger()

# Curated Pediatric / Geriatric / Pregnancy Clinical Reference Sets over Canonical Active Ingredients
PEDIATRIC_LIQUID_KEYWORDS = {"syrup", "suspension", "drops", "solution"}
FLUOROQUINOLONE_INGREDIENTS = {"levofloxacin", "ciprofloxacin", "ofloxacin", "moxifloxacin"}
BEERS_SEDATIVE_INGREDIENTS = {"cetirizine", "levocetirizine", "ebastine", "hydroxyzine", "diphenhydramine", "alprazolam", "clonazepam", "diazepam", "lorazepam"}
NSAID_INGREDIENTS = {"ibuprofen", "diclofenac", "naproxen", "aceclofenac", "ketorolac", "etoricoxib", "nimesulide"}
PREGNANCY_HIGH_CAUTION_INGREDIENTS = {"doxycycline", "methotrexate", "atorvastatin", "rosuvastatin", "simvastatin", "warfarin", "isotretinoin", "telmisartan", "ramipril", "enalapril", "losartan"}


def analyze_patient_context_for_medicines(
    profile_data: Optional[Dict[str, Any]],
    medicines: List[Any],
    structured_allergies: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Patient Context Screening Engine (MediLens 2.0):
    - Uses standardized active ingredients rather than raw brand substring heuristics.
    - Cross-checks structured allergy tree (Penicillin, Sulfa, NSAID, etc.).
    - Flags pediatric, geriatric (65+), and pregnancy review points with source citations.
    - Never issues unsupported treatment directives or weight-dose calculations without physician review.
    """
    if not profile_data:
        profile_data = {
            "name": "Patient",
            "age": None,
            "weight_kg": None,
            "gender": None,
            "allergies": [],
            "existing_conditions": [],
            "pregnancy_status": None,
            "age_category": "adult",
        }

    age = profile_data.get("age")
    weight_kg = profile_data.get("weight_kg")
    allergies = profile_data.get("allergies", []) or []
    pregnancy = str(profile_data.get("pregnancy_status") or "").lower()

    if age is not None:
        if age < 18:
            age_category = "pediatric"
        elif age >= 65:
            age_category = "older_adult"
        else:
            age_category = "adult"
    else:
        age_category = "adult"

    clinical_alerts: List[Dict[str, Any]] = []
    medicine_context_evaluations: List[Dict[str, Any]] = []

    # 1. Source-backed Structured Allergy Screening (Direct + Cross-Reactivity Tree)
    allergy_findings = screen_allergies(
        medicines,
        allergies=allergies,
        structured_allergies=structured_allergies,
    )
    clinical_alerts.extend(allergy_findings)

    for med in medicines:
        rec = _extract_med_record(med)
        if rec.get("is_explicitly_discontinued"):
            continue
        med_display = rec["name"]
        ings = rec["ingredients"]
        form_lower = (rec["form"] or "").lower()

        m_eval = {
            "medicine_name": med_display,
            "normalized_ingredients": rec["ingredients_list"],
            "age_category": age_category,
            "weight_considered": bool(weight_kg),
            "alerts": [a["message"] for a in allergy_findings if a["medicine"] == med_display],
        }

        # 2. Pediatric Evaluation (< 18 years)
        if age_category == "pediatric":
            is_liquid = any(w in form_lower for w in PEDIATRIC_LIQUID_KEYWORDS)
            if is_liquid and not weight_kg:
                msg = (
                    f"Pediatric Weight Unrecorded: '{med_display}' ({rec['form']}) typically uses weight-indexed dosing in children. "
                    f"Document current weight in patient profile and verify exact mL volume with the pediatrician or dispensing pharmacist."
                )
                clinical_alerts.append({
                    "title": f"Pediatric Documentation Check: {med_display}",
                    "type": "pediatric_weight_missing",
                    "category": "Pediatric Review",
                    "severity": "high",
                    "medicine": med_display,
                    "message": msg,
                    "action_required": "Confirm written dose and volume against child's current weight with doctor/pharmacist.",
                    "source": "WHO Model Formulary for Children",
                })
                m_eval["alerts"].append(msg)

            if (ings & FLUOROQUINOLONE_INGREDIENTS) and age is not None and age < 18:
                msg = (
                    f"Pediatric Clinical Review Required: Active fluoroquinolone ({', '.join(sorted(ings & FLUOROQUINOLONE_INGREDIENTS))}) "
                    f"in '{med_display}' requires explicit specialist confirmation in patients under 18 years."
                )
                clinical_alerts.append({
                    "title": f"Pediatric Regimen Review: {med_display}",
                    "type": "pediatric_age_restriction",
                    "category": "Age Advisory",
                    "severity": "high",
                    "medicine": med_display,
                    "message": msg,
                    "action_required": "Confirm indication directly with prescribing pediatrician before administration.",
                    "source": "FDA Fluoroquinolone Pediatric Labeling & CDSCO",
                })
                m_eval["alerts"].append(msg)

        # 3. Older Adult Considerations (65+ years, AGS Beers Criteria Reference)
        elif age_category == "older_adult":
            if ings & BEERS_SEDATIVE_INGREDIENTS:
                msg = (
                    f"Older Adult Sedation & Fall Advisory (AGS Beers Criteria): '{med_display}' contains "
                    f"{', '.join(sorted(ings & BEERS_SEDATIVE_INGREDIENTS))}, which can increase drowsiness or fall risk in adults 65+."
                )
                clinical_alerts.append({
                    "title": f"Geriatric Caution: {med_display}",
                    "type": "older_adult_caution",
                    "category": "Geriatric Review",
                    "severity": "moderate",
                    "medicine": med_display,
                    "message": msg,
                    "action_required": "Discuss fall precautions and timing with the treating physician or pharmacist.",
                    "source": "AGS Beers Criteria & WHO Polypharmacy Technical Report",
                })
                m_eval["alerts"].append(msg)

            if ings & NSAID_INGREDIENTS:
                msg = (
                    f"Older Adult Renal & GI Advisory: Oral NSAIDs such as '{med_display}' ({', '.join(sorted(ings & NSAID_INGREDIENTS))}) "
                    f"carry elevated gastrointestinal bleeding and renal strain risks in older adults."
                )
                clinical_alerts.append({
                    "title": f"Geriatric NSAID Review: {med_display}",
                    "type": "older_adult_nsaid",
                    "category": "Renal & GI Review",
                    "severity": "high",
                    "medicine": med_display,
                    "message": msg,
                    "action_required": "Confirm duration limit and gastroprotection needs with prescribing physician.",
                    "source": "AGS Beers Criteria & FDA NSAID Labeling",
                })
                m_eval["alerts"].append(msg)

        # 4. Pregnancy / Nursing Considerations
        if any(tok in pregnancy for tok in ("positive", "yes", "true", "pregnant")):
            matched_teratogens = ings & PREGNANCY_HIGH_CAUTION_INGREDIENTS
            if matched_teratogens:
                msg = (
                    f"PREGNANCY SAFETY ESCALATION: '{med_display}' contains {', '.join(sorted(matched_teratogens))}, "
                    f"which carries documented contraindications or caution during pregnancy."
                )
                clinical_alerts.append({
                    "title": f"Pregnancy Clinical Review Required: {med_display}",
                    "type": "pregnancy_contraindication",
                    "category": "Pregnancy Advisory",
                    "severity": "critical",
                    "medicine": med_display,
                    "message": msg,
                    "action_required": "Consult obstetrician / prescribing physician before taking this medication.",
                    "source": "FDA Pregnancy & Lactation Labeling Rule (PLLR)",
                })
                m_eval["alerts"].append(msg)

        medicine_context_evaluations.append(m_eval)

    return {
        "age_category": age_category,
        "age": age,
        "weight_kg": weight_kg,
        "allergies": allergies,
        "clinical_alerts": clinical_alerts,
        "medicine_evaluations": medicine_context_evaluations,
    }
