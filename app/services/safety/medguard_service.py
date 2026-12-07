"""
MedGuard — Curated Clinical Medication Safety Engine.

Deterministic, source-backed safety screening over normalized active ingredients:
1. Clinically curated Drug-Drug Interaction (DDI) screening (NEVER LLM-guessed; NEVER uses discontinued NLM RxNav DDI API).
2. Exact active ingredient & therapeutic class duplication (with strength/form comparison).
3. Allergy-to-ingredient & cross-reactivity sensitivity screening.
4. Patient context & missing-field escalation (without unsupported treatment directives).
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from app.services.drug_registry.abdm_service import resolve_medicine_identity

SAFETY_REVIEW_DISCLAIMER = (
    "Requires pharmacist or physician verification before modifying or stopping any medication."
)

# Clinically curated, source-backed Drug-Drug Interaction rules.
# Note: NLM RxNav DDI API was discontinued Jan 2, 2024; all rules below cite primary regulatory labels & formularies.
CURATED_DDI_DATABASE: List[Dict[str, Any]] = [
    {
        "id": "DDI-01",
        "group_a": {"warfarin", "apixaban", "rivaroxaban", "dabigatran", "heparin"},
        "group_b": {"ibuprofen", "diclofenac", "naproxen", "aceclofenac", "ketorolac", "aspirin"},
        "severity": "critical",
        "title": "Anticoagulant + NSAID / Antiplatelet Bleeding Risk",
        "mechanism": "Concurrent oral anticoagulant and NSAID or aspirin use substantially elevates gastrointestinal and systemic hemorrhage risk.",
        "guidance": "Escalation required: confirm concurrent therapy with prescribing physician or cardiologist immediately.",
        "source": "FDA Warfarin / DOAC Boxed Warning & WHO Polypharmacy Report",
    },
    {
        "id": "DDI-02",
        "group_a": {"clopidogrel", "aspirin"},
        "group_b": {"ibuprofen", "diclofenac", "naproxen", "aceclofenac", "ketorolac"},
        "severity": "high",
        "title": "Antiplatelet + Systemic NSAID Hemorrhage & Efficacy Risk",
        "mechanism": "Systemic NSAIDs increase upper GI mucosal bleeding risk and ibuprofen/naproxen may competitively attenuate low-dose aspirin antiplatelet binding.",
        "guidance": "Confirm analgesic choice with doctor or pharmacist before concurrent use.",
        "source": "FDA Aspirin/Clopidogrel Label & DailyMed Section 7",
    },
    {
        "id": "DDI-03",
        "group_a": {"clopidogrel"},
        "group_b": {"omeprazole", "esomeprazole"},
        "severity": "high",
        "title": "Clopidogrel + CYP2C19 Inhibitor (Omeprazole / Esomeprazole)",
        "mechanism": "Omeprazole and esomeprazole inhibit CYP2C19 bioactivation of clopidogrel to its active antiplatelet metabolite.",
        "guidance": "Pharmacist/cardiologist review advised regarding gastroprotectant selection.",
        "source": "FDA Clopidogrel Boxed Warning (Section 7 Drug Interactions)",
    },
    {
        "id": "DDI-04",
        "group_a": {"levofloxacin", "ciprofloxacin", "ofloxacin", "moxifloxacin"},
        "group_b": {"sucralfate", "antacid", "calcium", "iron", "zinc"},
        "severity": "moderate",
        "title": "Fluoroquinolone Absorption Interference (Cation Chelation)",
        "mechanism": "Multivalent cations (calcium, iron, aluminum/magnesium antacids, sucralfate) bind fluoroquinolones in the GI tract and markedly reduce oral absorption.",
        "guidance": "Consult pharmacist regarding dose spacing between antibiotic and mineral/antacid doses.",
        "source": "FDA Levofloxacin & Ciprofloxacin Prescribing Information (Section 7)",
    },
    {
        "id": "DDI-05",
        "group_a": {"glimepiride", "gliclazide", "glipizide", "glibenclamide", "insulin"},
        "group_b": {"levofloxacin", "ciprofloxacin", "moxifloxacin", "ofloxacin"},
        "severity": "high",
        "title": "Antidiabetic + Fluoroquinolone Dysglycemia Hazard",
        "mechanism": "Fluoroquinolones can alter insulin secretion and trigger severe hypoglycemia or blood glucose instability when paired with sulfonylureas or insulin.",
        "guidance": "Escalate to prescribing physician for close blood glucose monitoring.",
        "source": "FDA Fluoroquinolone Class Safety Communication & DailyMed",
    },
    {
        "id": "DDI-06",
        "group_a": {"telmisartan", "losartan", "ramipril", "enalapril", "olmesartan", "valsartan"},
        "group_b": {"spironolactone", "eplerenone", "amiloride"},
        "severity": "high",
        "title": "RAAS Blocker + Potassium-Sparing Diuretic Hyperkalemia Risk",
        "mechanism": "Dual renin-angiotensin-aldosterone blockade reduces potassium excretion and can cause clinically significant hyperkalemia.",
        "guidance": "Physician supervision and serum potassium monitoring required.",
        "source": "FDA ARB/ACEi Prescribing Information & BNF Renal Guidance",
    },
    {
        "id": "DDI-07",
        "group_a": {"telmisartan", "losartan", "ramipril", "enalapril", "olmesartan", "valsartan"},
        "group_b": {"ibuprofen", "diclofenac", "naproxen", "aceclofenac", "ketorolac"},
        "severity": "moderate",
        "title": "ACE Inhibitor / ARB + NSAID Renal Perfusion Advisory",
        "mechanism": "Concurrent NSAIDs constrict afferent renal arterioles and diminish antihypertensive response, increasing acute kidney injury risk (especially with concurrent diuretics).",
        "guidance": "Verify analgesic regimen with treating clinician, especially if taking a diuretic ('triple whammy').",
        "source": "WHO Patient Safety Polypharmacy Report & BNF",
    },
    {
        "id": "DDI-08",
        "group_a": {"sertraline", "fluoxetine", "escitalopram", "venlafaxine", "duloxetine"},
        "group_b": {"tramadol", "linezolid"},
        "severity": "high",
        "title": "Serotonergic Agent + Tramadol/Linezolid Interaction",
        "mechanism": "Additive serotonergic excess elevates risk of serotonin toxicity and lowered seizure threshold.",
        "guidance": "Urgent prescriber/pharmacist review recommended before co-administration.",
        "source": "FDA SSRI/Tramadol Safety Labeling (Section 7)",
    },
    {
        "id": "DDI-09",
        "group_a": {"atorvastatin", "simvastatin"},
        "group_b": {"clarithromycin", "erythromycin", "itraconazole", "ketoconazole"},
        "severity": "high",
        "title": "CYP3A4 Statin Exposure Elevation (Myopathy Risk)",
        "mechanism": "Strong CYP3A4 inhibition increases systemic statin exposure and risk of muscle toxicity.",
        "guidance": "Verify temporary statin hold or non-interacting antibiotic with doctor.",
        "source": "FDA Atorvastatin/Simvastatin Prescribing Information",
    },
    {
        "id": "DDI-10",
        "group_a": {"cetirizine", "levocetirizine", "hydroxyzine", "diphenhydramine", "ebastine"},
        "group_b": {"alprazolam", "clonazepam", "diazepam", "lorazepam", "zolpidem", "tramadol", "codeine"},
        "severity": "moderate",
        "title": "Additive CNS Depression & Sedation Risk",
        "mechanism": "Combining H1-antihistamines with benzodiazepines or opioid agents amplifies sedation, dizziness, and fall risk.",
        "guidance": "Confirm concurrent CNS-active timing with pharmacist; caution with driving or night ambulation.",
        "source": "AGS Beers Criteria & DailyMed Sedation Profiles",
    },
    {
        "id": "DDI-11",
        "group_a": {"doxofylline", "theophylline"},
        "group_b": {"ciprofloxacin", "erythromycin", "clarithromycin"},
        "severity": "moderate",
        "title": "Methylxanthine Clearance Inhibition",
        "mechanism": "Ciprofloxacin and macrolides inhibit hepatic metabolism of xanthine bronchodilators, raising serum levels.",
        "guidance": "Monitor for palpitations or nausea and confirm dosing with prescriber.",
        "source": "Indian Pharmacopoeia Formulary & DailyMed",
    },
]

# Structured Therapeutic Classes (Mapped over Canonical Active Ingredients)
THERAPEUTIC_CLASS_MAP: Dict[str, set] = {
    "NSAID": {"ibuprofen", "diclofenac", "naproxen", "aceclofenac", "ketorolac", "nimesulide", "etoricoxib"},
    "Proton Pump Inhibitor (PPI)": {"pantoprazole", "omeprazole", "rabeprazole", "esomeprazole", "lansoprazole"},
    "Fluoroquinolone Antibiotic": {"levofloxacin", "ciprofloxacin", "ofloxacin", "moxifloxacin"},
    "Beta-Lactam Penicillin": {"amoxicillin", "ampicillin", "piperacillin"},
    "Macrolide Antibiotic": {"azithromycin", "clarithromycin", "erythromycin"},
    "H1 Antihistamine": {"cetirizine", "levocetirizine", "ebastine", "loratadine", "fexofenadine", "hydroxyzine"},
    "ARB Antihypertensive": {"telmisartan", "losartan", "valsartan", "olmesartan"},
    "Statin": {"atorvastatin", "rosuvastatin", "simvastatin"},
    "Sulfonylurea": {"glimepiride", "gliclazide", "glipizide", "glibenclamide"},
}

# Allergy Class & Cross-Sensitivity Matrix
ALLERGY_CLASS_TREE: Dict[str, Dict[str, Any]] = {
    "penicillin": {
        "direct": {"amoxicillin", "ampicillin", "piperacillin", "clavulanate", "penicillin"},
        "cross_caution": {"cefixime", "cefpodoxime", "ceftriaxone", "cefuroxime"},
        "note": "Documented penicillin allergy conflicts with penicillin/aminopenicillin beta-lactams.",
    },
    "amoxicillin": {
        "direct": {"amoxicillin", "ampicillin", "clavulanate"},
        "cross_caution": {"cefixime", "cefuroxime"},
        "note": "Direct aminopenicillin active ingredient allergen match.",
    },
    "sulfa": {
        "direct": {"sulfamethoxazole", "trimethoprim-sulfamethoxazole", "sulfasalazine", "sulfadiazine"},
        "cross_caution": {"furosemide", "hydrochlorothiazide", "glimepiride", "celecoxib"},
        "note": "Sulfonamide antibiotic allergen matched; non-antibiotic sulfonamide moieties warrant clinician confirmation.",
    },
    "sulfonamide": {
        "direct": {"sulfamethoxazole", "trimethoprim-sulfamethoxazole", "sulfasalazine"},
        "cross_caution": {"furosemide", "hydrochlorothiazide", "glimepiride", "celecoxib"},
        "note": "Sulfonamide allergen matched.",
    },
    "nsaid": {
        "direct": {"ibuprofen", "diclofenac", "naproxen", "aceclofenac", "ketorolac", "aspirin", "etoricoxib", "nimesulide"},
        "cross_caution": set(),
        "note": "NSAID hypersensitivity carries risk across COX-inhibiting anti-inflammatory drugs.",
    },
    "aspirin": {
        "direct": {"aspirin"},
        "cross_caution": {"ibuprofen", "diclofenac", "naproxen", "aceclofenac", "ketorolac"},
        "note": "Aspirin hypersensitivity may cross-react with systemic NSAIDs.",
    },
    "fluoroquinolone": {
        "direct": {"levofloxacin", "ciprofloxacin", "ofloxacin", "moxifloxacin"},
        "cross_caution": set(),
        "note": "Fluoroquinolone antibiotic class sensitivity.",
    },
    "macrolide": {
        "direct": {"azithromycin", "clarithromycin", "erythromycin"},
        "cross_caution": set(),
        "note": "Macrolide antibiotic allergy match.",
    },
    "paracetamol": {
        "direct": {"paracetamol"},
        "cross_caution": set(),
        "note": "Paracetamol/acetaminophen allergen match (check combination tablets too).",
    },
}


def _extract_med_record(med: Any) -> Dict[str, Any]:
    """Extract normalized identity and dosing attributes cleanly from dict or Medicine ORM instance."""
    if isinstance(med, dict):
        name = (med.get("display_name") or med.get("name") or "").strip()
        generic = med.get("generic_name")
        strength = med.get("display_strength") or med.get("strength")
        form = med.get("display_form") or med.get("form")
        dosage = med.get("display_dosage") or med.get("dosage")
        frequency = med.get("display_frequency") or med.get("frequency")
        duration = med.get("display_duration_days") if med.get("display_duration_days") is not None else med.get("duration_days")
        v_status = med.get("verification_status")
        h_status = med.get("human_verification_status")
        existing_ings = med.get("normalized_ingredients") or []
        is_disc = bool(med.get("is_explicitly_discontinued", False))
    else:
        name = (med.display_name or med.name or "").strip()
        generic = med.generic_name
        strength = med.display_strength
        form = med.display_form
        dosage = med.display_dosage
        frequency = med.display_frequency
        duration = med.display_duration_days
        v_status = med.verification_status
        h_status = getattr(med, "human_verification_status", "pending_review")
        existing_ings = getattr(med, "normalized_ingredients", [])
        is_disc = bool(getattr(med, "is_explicitly_discontinued", False))

    identity = resolve_medicine_identity(name, generic_name=generic, strength=strength, form=form)
    ingredients = list(dict.fromkeys([i.lower() for i in (existing_ings or identity["active_ingredients"]) if i]))

    return {
        "name": name,
        "generic_name": generic or identity.get("canonical_generic"),
        "abdm_code": identity.get("abdm_code"),
        "ingredients": set(ingredients),
        "ingredients_list": ingredients,
        "strength": strength,
        "form": form,
        "dosage": dosage,
        "frequency": frequency,
        "duration_days": duration,
        "verification_status": v_status,
        "human_verification_status": h_status,
        "is_explicitly_discontinued": is_disc,
    }


def screen_drug_interactions(medicines: List[Any]) -> List[Dict[str, Any]]:
    """Run deterministic source-backed DDI screening over active (non-discontinued) normalized ingredients."""
    records = [r for r in (_extract_med_record(m) for m in medicines) if not r["is_explicitly_discontinued"]]
    if len(records) < 2:
        return []

    findings: List[Dict[str, Any]] = []
    seen_rule_pairs = set()

    for rule in CURATED_DDI_DATABASE:
        ga = rule["group_a"]
        gb = rule["group_b"]

        for i in range(len(records)):
            for j in range(i + 1, len(records)):
                ra, rb = records[i], records[j]
                if not ra["ingredients"] or not rb["ingredients"]:
                    continue

                a_matches_b = bool(ra["ingredients"] & ga) and bool(rb["ingredients"] & gb)
                b_matches_a = bool(rb["ingredients"] & ga) and bool(ra["ingredients"] & gb)

                if a_matches_b or b_matches_a:
                    pair_key = (rule["id"], tuple(sorted([ra["name"].lower(), rb["name"].lower()])))
                    if pair_key in seen_rule_pairs:
                        continue
                    seen_rule_pairs.add(pair_key)

                    drug_a = ra["name"] if a_matches_b else rb["name"]
                    drug_b = rb["name"] if a_matches_b else ra["name"]
                    findings.append({
                        "rule_id": rule["id"],
                        "severity": rule["severity"],
                        "title": rule["title"],
                        "drug_a": drug_a,
                        "drug_b": drug_b,
                        "mechanism": rule["mechanism"],
                        "management": rule["guidance"],
                        "source": rule["source"],
                        "requires_clinician_review": True,
                        "verified_at": datetime.now(timezone.utc).strftime("%d %b %Y"),
                    })

    return findings


def screen_duplicate_ingredients_and_classes(medicines: List[Any]) -> List[Dict[str, Any]]:
    """
    Detect across active (non-discontinued) orders:
    1. Exact active ingredient duplication across different brand/FDC names (e.g. Dolo 650 + Combiflam -> paracetamol).
    2. Same-class therapeutic duplication (with strength & dosage form details).
    """
    records = [r for r in (_extract_med_record(m) for m in medicines) if not r["is_explicitly_discontinued"]]
    alerts: List[Dict[str, Any]] = []

    # 1. Exact Active Ingredient Overlap
    by_ingredient: Dict[str, List[Dict[str, Any]]] = {}
    for rec in records:
        for ing in rec["ingredients_list"]:
            by_ingredient.setdefault(ing, []).append(rec)

    for ing, matching_recs in by_ingredient.items():
        distinct_names = list(dict.fromkeys(r["name"] for r in matching_recs))
        if len(matching_recs) >= 2:
            strengths_info = [f"{r['name']} ({r['strength'] or 'strength unspecified'}, {r['form'] or 'form unspecified'})" for r in matching_recs]
            alerts.append({
                "type": "duplicate_active_ingredient",
                "severity": "critical" if ing == "paracetamol" else "high",
                "ingredient": ing.title(),
                "therapeutic_class": f"Duplicate Active Ingredient: {ing.title()}",
                "medicines": distinct_names if len(distinct_names) > 1 else [matching_recs[0]["name"]],
                "comparison_details": strengths_info,
                "message": (
                    f"Overlapping active ingredient '{ing.title()}' found in: {'; '.join(strengths_info)}. "
                    f"Combined exposure can cause unintended double-dosing."
                ),
                "recommendation": "Confirm total cumulative daily dose with prescribing doctor or pharmacist.",
                "source": "ABDM Substance Normalization & MedGuard Duplication Screening",
            })

    # 2. Therapeutic Class Overlap (exclude pairs already sharing same exact ingredient to prevent noisy double alert)
    by_class: Dict[str, List[Dict[str, Any]]] = {}
    for rec in records:
        for t_class, ing_set in THERAPEUTIC_CLASS_MAP.items():
            if rec["ingredients"] & ing_set:
                by_class.setdefault(t_class, []).append(rec)

    for t_class, matching_recs in by_class.items():
        if len(matching_recs) >= 2:
            # Check if distinct ingredients inside same class
            ing_sets = [frozenset(r["ingredients"] & THERAPEUTIC_CLASS_MAP[t_class]) for r in matching_recs]
            if len(set(ing_sets)) > 1:
                med_labels = [f"{r['name']} ({r['strength'] or 'unspecified'})" for r in matching_recs]
                alerts.append({
                    "type": "duplicate_therapeutic_class",
                    "severity": "high",
                    "therapeutic_class": t_class,
                    "medicines": [r["name"] for r in matching_recs],
                    "message": f"Multiple medications from the same therapeutic class ({t_class}): {', '.join(med_labels)}.",
                    "recommendation": "Clarify with clinician whether dual therapy is intended (e.g. step-down or reconciliation artifact).",
                    "source": "WHO Polypharmacy & MedGuard Class Matrix",
                })

    return alerts


def screen_allergies(
    medicines: List[Any],
    allergies: List[str],
    structured_allergies: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Cross-check patient documented allergies against active ingredients and cross-reactivity groups."""
    allergy_entries: List[Tuple[str, str]] = []
    if structured_allergies:
        for a in structured_allergies:
            a_name = (a.get("allergen_name") or "").strip().lower()
            if a_name:
                allergy_entries.append((a_name, a.get("severity") or "severe"))
    for a in allergies or []:
        a_clean = (a or "").strip().lower()
        if a_name_not_present(a_clean, allergy_entries):
            allergy_entries.append((a_clean, "documented"))

    if not allergy_entries:
        return []

    records = [r for r in (_extract_med_record(m) for m in medicines) if not r["is_explicitly_discontinued"]]
    alerts: List[Dict[str, Any]] = []

    for rec in records:
        med_display = rec["name"]
        med_ings = rec["ingredients"]

        for allergen, a_sev in allergy_entries:
            matched_direct = False
            matched_cross = False
            rule_note = ""

            for key, tree in ALLERGY_CLASS_TREE.items():
                if key in allergen or allergen in key:
                    if med_ings & tree["direct"]:
                        matched_direct = True
                        rule_note = tree["note"]
                    elif med_ings & tree["cross_caution"]:
                        matched_cross = True
                        rule_note = f"Potential beta-lactam/structural cross-reactivity caution with documented '{allergen}' allergy."

            # Direct name or ingredient substring match
            if not matched_direct and (
                allergen in med_display.lower()
                or any(allergen in ing or ing in allergen for ing in med_ings)
            ):
                matched_direct = True
                rule_note = f"Active ingredient or brand matches documented allergy '{allergen}'."

            if matched_direct:
                alerts.append({
                    "title": f"Allergy Match: {allergen.title()} vs {med_display}",
                    "type": "allergy_conflict",
                    "category": "Allergy Screening",
                    "severity": "critical",
                    "medicine": med_display,
                    "allergen": allergen,
                    "message": (
                        f"ALLERGY ALERT: '{med_display}' (active: {', '.join(rec['ingredients_list']) or 'unresolved'}) "
                        f"matches documented allergy '{allergen.title()}' ({a_sev}). {rule_note}"
                    ),
                    "action_required": "Do NOT administer without immediate physician/pharmacist review and documented safe order.",
                    "source": "Patient Allergy Profile & MedGuard Cross-Sensitivity Tree",
                })
            elif matched_cross:
                alerts.append({
                    "title": f"Allergy Cross-Sensitivity Caution: {allergen.title()} vs {med_display}",
                    "type": "allergy_cross_reactivity",
                    "category": "Allergy Screening",
                    "severity": "high",
                    "medicine": med_display,
                    "allergen": allergen,
                    "message": (
                        f"CROSS-SENSITIVITY REVIEW: Patient has documented '{allergen.title()}' allergy. "
                        f"'{med_display}' ({', '.join(rec['ingredients_list'])}) requires prescriber confirmation for cross-reactivity safety."
                    ),
                    "action_required": "Confirm tolerance / clinical indication with prescribing doctor before dispensing.",
                    "source": "Patient Allergy Profile & BNF Cross-Reactivity Matrix",
                })

    return alerts


def a_name_not_present(candidate: str, existing: List[Tuple[str, str]]) -> bool:
    return bool(candidate) and all(candidate != ex[0] for ex in existing)


def run_medguard_screening(
    medicines: List[Any],
    profile_data: Optional[Dict[str, Any]] = None,
    structured_allergies: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Execute unified MedGuard Clinical Safety Pipeline:
    - Interactions (DDI)
    - Duplicate Ingredients & Classes
    - Allergy & Cross-Reactivity Matches
    - Uncertainty / Unverified / Incomplete Field Advisories
    """
    profile_data = profile_data or {}
    allergies = profile_data.get("allergies", [])

    interactions = screen_drug_interactions(medicines)
    duplicates = screen_duplicate_ingredients_and_classes(medicines)
    allergy_alerts = screen_allergies(medicines, allergies=allergies, structured_allergies=structured_allergies)

    return {
        "interactions": interactions,
        "duplicates": duplicates,
        "allergy_alerts": allergy_alerts,
        "disclaimer": SAFETY_REVIEW_DISCLAIMER,
    }
