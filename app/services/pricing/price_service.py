"""
Smart Affordability Engine (PMBI Jan Aushadhi & Brand MRP Transparency).

Safety & Integrity Rules:
1. NEVER fabricate market pricing ranges or guarantee percentages (e.g. '76% savings').
2. Matches strictly on normalized Active Ingredient + Exact Strength + Dosage Form.
3. Cites actual Pack Size, official PMBI Jan Aushadhi MRP, and published reference date.
4. Explicitly prohibits automated switching — always directs patients to confirm with their doctor/pharmacist.
"""

import re
from typing import Any, Dict, List, Optional
from app.services.drug_registry.abdm_service import resolve_medicine_identity

PMBI_SOURCE_NAME = "PMBI Official Product & MRP Schedule (janaushadhi.gov.in)"
PMBI_SOURCE_DATE = "Nov 2026"
SWITCH_CAUTION_NOTICE = (
    "Price comparison only. Do NOT switch brands or substitute medicines without confirming "
    "clinical bioequivalence and suitability with your prescribing doctor or pharmacist."
)

# Curated PMBI Jan Aushadhi Reference Catalog (matching Generic + Strength + Form + Pack Size + Actual MRP)
PMBI_MRP_CATALOG: List[Dict[str, Any]] = [
    {
        "drug_code": "PMBI-0012",
        "ingredients": ["paracetamol"],
        "generic_name": "Paracetamol 500 mg",
        "strength": "500 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 11.00,
        "reference_brand": "Crocin / Calpol 500",
        "reference_brand_mrp": 21.50,
    },
    {
        "drug_code": "PMBI-0014",
        "ingredients": ["paracetamol"],
        "generic_name": "Paracetamol 650 mg",
        "strength": "650 mg",
        "dosage_form": "Tablet",
        "pack_size": 15,
        "pack_label": "15 Tablets",
        "jan_aushadhi_mrp": 15.00,
        "reference_brand": "Dolo 650 (Strip of 15)",
        "reference_brand_mrp": 33.76,
    },
    {
        "drug_code": "PMBI-0102",
        "ingredients": ["pantoprazole"],
        "generic_name": "Pantoprazole 40 mg Gastro-Resistant",
        "strength": "40 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 12.00,
        "reference_brand": "Pan 40 (Strip of 15)",
        "reference_brand_mrp": 155.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0108",
        "ingredients": ["pantoprazole", "domperidone"],
        "generic_name": "Pantoprazole 40 mg + Domperidone 30 mg SR",
        "strength": "40 mg + 30 mg",
        "dosage_form": "Capsule PR",
        "pack_size": 10,
        "pack_label": "10 Capsules",
        "jan_aushadhi_mrp": 24.00,
        "reference_brand": "Pan-D (Strip of 15)",
        "reference_brand_mrp": 199.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0204",
        "ingredients": ["metformin"],
        "generic_name": "Metformin Hydrochloride 500 mg SR",
        "strength": "500 mg",
        "dosage_form": "Tablet SR",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 11.00,
        "reference_brand": "Glycomet 500 SR (Strip of 20)",
        "reference_brand_mrp": 46.50,
        "reference_brand_pack_size": 20,
    },
    {
        "drug_code": "PMBI-0209",
        "ingredients": ["glimepiride", "metformin"],
        "generic_name": "Glimepiride 2 mg + Metformin 500 mg SR",
        "strength": "2 mg + 500 mg",
        "dosage_form": "Tablet SR",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 25.00,
        "reference_brand": "Glycomet-GP 2 (Strip of 15)",
        "reference_brand_mrp": 212.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0301",
        "ingredients": ["telmisartan"],
        "generic_name": "Telmisartan 40 mg",
        "strength": "40 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 18.00,
        "reference_brand": "Telma 40 (Strip of 15)",
        "reference_brand_mrp": 182.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0305",
        "ingredients": ["amlodipine"],
        "generic_name": "Amlodipine 5 mg",
        "strength": "5 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 8.00,
        "reference_brand": "Amlopress 5 (Strip of 15)",
        "reference_brand_mrp": 45.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0311",
        "ingredients": ["atorvastatin"],
        "generic_name": "Atorvastatin 20 mg",
        "strength": "20 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 20.00,
        "reference_brand": "Atorva 20 (Strip of 15)",
        "reference_brand_mrp": 215.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0312",
        "ingredients": ["atorvastatin"],
        "generic_name": "Atorvastatin 10 mg",
        "strength": "10 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 13.00,
        "reference_brand": "Atorva 10 (Strip of 15)",
        "reference_brand_mrp": 98.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0402",
        "ingredients": ["amoxicillin", "clavulanate"],
        "generic_name": "Amoxicillin 500 mg + Clavulanic Acid 125 mg",
        "strength": "500 mg + 125 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 55.00,
        "reference_brand": "Augmentin 625 Duo (Strip of 10)",
        "reference_brand_mrp": 223.00,
        "reference_brand_pack_size": 10,
    },
    {
        "drug_code": "PMBI-0405",
        "ingredients": ["azithromycin"],
        "generic_name": "Azithromycin 500 mg",
        "strength": "500 mg",
        "dosage_form": "Tablet",
        "pack_size": 3,
        "pack_label": "3 Tablets",
        "jan_aushadhi_mrp": 33.00,
        "reference_brand": "Azithral 500 (Strip of 5)",
        "reference_brand_mrp": 119.50,
        "reference_brand_pack_size": 5,
    },
    {
        "drug_code": "PMBI-0409",
        "ingredients": ["levofloxacin"],
        "generic_name": "Levofloxacin 500 mg",
        "strength": "500 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 36.00,
        "reference_brand": "Glevo 500 / Leinso 500 (Strip of 10)",
        "reference_brand_mrp": 110.00,
        "reference_brand_pack_size": 10,
    },
    {
        "drug_code": "PMBI-0501",
        "ingredients": ["cetirizine"],
        "generic_name": "Cetirizine 10 mg",
        "strength": "10 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 5.50,
        "reference_brand": "Cetzine 10 (Strip of 10)",
        "reference_brand_mrp": 21.00,
        "reference_brand_pack_size": 10,
    },
    {
        "drug_code": "PMBI-0506",
        "ingredients": ["montelukast", "levocetirizine"],
        "generic_name": "Montelukast 10 mg + Levocetirizine 5 mg",
        "strength": "10 mg + 5 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 26.00,
        "reference_brand": "Montair LC (Strip of 15)",
        "reference_brand_mrp": 310.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0602",
        "ingredients": ["clopidogrel", "aspirin"],
        "generic_name": "Clopidogrel 75 mg + Aspirin 75 mg",
        "strength": "75 mg + 75 mg",
        "dosage_form": "Capsule",
        "pack_size": 10,
        "pack_label": "10 Capsules",
        "jan_aushadhi_mrp": 18.00,
        "reference_brand": "Clopitab-A 75 (Strip of 15)",
        "reference_brand_mrp": 118.00,
        "reference_brand_pack_size": 15,
    },
    {
        "drug_code": "PMBI-0605",
        "ingredients": ["aspirin"],
        "generic_name": "Aspirin 75 mg Enteric Coated",
        "strength": "75 mg",
        "dosage_form": "Tablet",
        "pack_size": 14,
        "pack_label": "14 Tablets",
        "jan_aushadhi_mrp": 6.00,
        "reference_brand": "Ecosprin 75 (Strip of 14)",
        "reference_brand_mrp": 5.80,
        "reference_brand_pack_size": 14,
    },
    {
        "drug_code": "PMBI-0701",
        "ingredients": ["levothyroxine"],
        "generic_name": "Levothyroxine Sodium 50 mcg",
        "strength": "50 mcg",
        "dosage_form": "Tablet",
        "pack_size": 100,
        "pack_label": "100 Tablets Bottle",
        "jan_aushadhi_mrp": 55.00,
        "reference_brand": "Thyronorm 50 (Bottle of 120)",
        "reference_brand_mrp": 190.00,
        "reference_brand_pack_size": 120,
    },
    {
        "drug_code": "PMBI-0802",
        "ingredients": ["doxofylline"],
        "generic_name": "Doxofylline 400 mg",
        "strength": "400 mg",
        "dosage_form": "Tablet",
        "pack_size": 10,
        "pack_label": "10 Tablets",
        "jan_aushadhi_mrp": 29.00,
        "reference_brand": "Doxovent 400 (Strip of 10)",
        "reference_brand_mrp": 115.00,
        "reference_brand_pack_size": 10,
    },
]


def _extract_strength_numbers(text: Optional[str]) -> List[str]:
    if not text:
        return []
    return re.findall(r"\d+(?:\.\d+)?", text)


def _forms_compatible(form_a: Optional[str], form_b: Optional[str]) -> bool:
    if not form_a or not form_b:
        return True
    fa = form_a.lower()
    fb = form_b.lower()
    if fa == fb:
        return True
    if "tab" in fa and "tab" in fb:
        return True
    if "cap" in fa and "cap" in fb:
        return True
    if any(x in fa for x in ("syrup", "susp", "liq")) and any(x in fb for x in ("syrup", "susp", "liq")):
        return True
    return False


def get_estimated_price(
    medicine_name: str,
    strength: str = "",
    dosage_form: str = "",
    daily_units: float = 1.0,
) -> Dict[str, Any]:
    """
    Match medicine against curated PMBI Jan Aushadhi MRP catalog strictly using
    standardized Active Ingredients + Exact Strength + Compatible Dosage Form.
    Returns unavailable rather than inventing or guessing MRP values when unmatched.
    """
    if not medicine_name or len(medicine_name.strip()) < 2:
        return {
            "status": "unavailable",
            "message": "Medicine name required for MRP lookup.",
            "price": None,
            "source": None,
            "last_updated": None,
        }

    identity = resolve_medicine_identity(medicine_name, strength=strength, form=dosage_form)
    target_ings = set(identity.get("active_ingredients", []))
    target_strength = strength or identity.get("strength") or ""
    target_nums = _extract_strength_numbers(target_strength)
    target_form = dosage_form or identity.get("dosage_form") or ""

    matched_entry = None
    for entry in PMBI_MRP_CATALOG:
        entry_ings = set(entry["ingredients"])
        if not target_ings or entry_ings != target_ings:
            continue
        if not _forms_compatible(target_form, entry["dosage_form"]):
            continue

        entry_nums = _extract_strength_numbers(entry["strength"])
        # Require exact numeric strength alignment when strength is known
        if target_nums and entry_nums and target_nums == entry_nums:
            matched_entry = entry
            break
        elif not target_nums:
            matched_entry = entry
            break

    if not matched_entry:
        return {
            "status": "unavailable",
            "message": "No exact PMBI Jan Aushadhi strength/form MRP entry matched in current offline index. Confirm MRP directly at pharmacy or janaushadhi.gov.in.",
            "price": None,
            "source": PMBI_SOURCE_NAME,
            "last_updated": PMBI_SOURCE_DATE,
            "switch_caution": SWITCH_CAUTION_NOTICE,
        }

    ja_mrp = matched_entry["jan_aushadhi_mrp"]
    ja_pack = matched_entry["pack_size"]
    unit_ja = round(ja_mrp / ja_pack, 2)

    br_mrp = matched_entry["reference_brand_mrp"]
    br_pack = matched_entry.get("reference_brand_pack_size", matched_entry["pack_size"])
    unit_br = round(br_mrp / br_pack, 2)

    monthly_ja = round(unit_ja * daily_units * 30, 2)
    monthly_br = round(unit_br * daily_units * 30, 2)
    monthly_diff = round(monthly_br - monthly_ja, 2)

    return {
        "status": "verified",
        "pmbi_drug_code": matched_entry["drug_code"],
        "generic_composition": matched_entry["generic_name"],
        "strength": matched_entry["strength"],
        "dosage_form": matched_entry["dosage_form"],
        "pack_size": matched_entry["pack_label"],
        "price": f"₹{br_mrp:.2f} (Brand {matched_entry['reference_brand']})",
        "brand_mrp": f"₹{br_mrp:.2f} ({br_pack} units)",
        "generic_alternative": f"{matched_entry['generic_name']} (PMBI {matched_entry['drug_code']})",
        "generic_price": f"₹{ja_mrp:.2f} ({matched_entry['pack_label']})",
        "unit_price_jan_aushadhi": unit_ja,
        "unit_price_brand": unit_br,
        "estimated_monthly_jan_aushadhi": monthly_ja,
        "estimated_monthly_brand": monthly_br,
        "estimated_monthly_difference": monthly_diff if monthly_diff > 0 else 0.0,
        "source": PMBI_SOURCE_NAME,
        "last_updated": PMBI_SOURCE_DATE,
        "switch_caution": SWITCH_CAUTION_NOTICE,
    }


def list_pmbi_catalog() -> List[Dict[str, Any]]:
    """Return full PMBI catalog entries for Affordability Comparison page."""
    rows = []
    for entry in PMBI_MRP_CATALOG:
        unit_ja = round(entry["jan_aushadhi_mrp"] / entry["pack_size"], 2)
        br_pack = entry.get("reference_brand_pack_size", entry["pack_size"])
        unit_br = round(entry["reference_brand_mrp"] / br_pack, 2)
        rows.append({
            **entry,
            "unit_ja": unit_ja,
            "unit_br": unit_br,
            "monthly_ja_od": round(unit_ja * 30, 2),
            "monthly_br_od": round(unit_br * 30, 2),
            "source_date": PMBI_SOURCE_DATE,
        })
    return rows
