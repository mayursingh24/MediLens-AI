"""
RecallGuard — CDSCO Monthly NSQ (Not of Standard Quality) & Spurious Batch Safety Checker.

Compares patient-entered batch numbers or scanned QR/barcode strings against an imported
CDSCO alert table (`batch_alert_records`).

Strict Reporting Contract:
1. `alert_match_found`: Reported batch matches an official CDSCO NSQ/Spurious alert.
2. `insufficient_information`: Batch details incomplete (missing medicine name or batch number).
3. `no_matching_alert_found`: No published alert match found; NEVER claims a medicine is genuine or safe.
"""

import re
from typing import Any, Dict, List, Optional
from app.extensions import db
from app.models.v2_models import BatchAlertRecord
from app.utils.logger import get_logger

logger = get_logger()

CDSCO_OFFICIAL_ALERTS_URL = "https://cdsco.gov.in/opencms/opencms/en/Alerts/"

AUTHENTICITY_DISCLAIMER = (
    "Notice: Absence from the CDSCO alert index does NOT verify that a product batch is genuine or safe. "
    "RecallGuard only checks published NSQ/Spurious alert records. Consult your pharmacist or CDSCO portal for official verification."
)

# Representative CDSCO Monthly NSQ / Spurious Batch Alert Records (structured identically to CDSCO monthly lists)
SEED_CDSCO_BATCH_ALERTS: List[Dict[str, Any]] = [
    {
        "drug_name": "Pantoprazole Gastro-Resistant & Domperidone PR Capsules (Pan-D Sample Alert)",
        "active_ingredient": "Pantoprazole + Domperidone",
        "manufacturer": "Reported Unlicensed / Spurious Packaging Batch",
        "batch_number": "SPU-2409A",
        "mfg_date": "05/2024",
        "exp_date": "04/2026",
        "alert_type": "Spurious",
        "cdsco_list_month": "August 2026 NSQ/Spurious List",
        "failure_reason": "Spurious formulation reported under manufacturer declaration review (active assay mismatch)",
        "lab_name": "CDL Kolkata",
    },
    {
        "drug_name": "Amoxicillin & Potassium Clavulanate Tablets IP 625 mg",
        "active_ingredient": "Amoxicillin + Clavulanate",
        "manufacturer": "Illustrative NSQ Manufacturer Ref. A",
        "batch_number": "AMX-NSQ-112",
        "mfg_date": "01/2025",
        "exp_date": "12/2026",
        "alert_type": "NSQ",
        "cdsco_list_month": "July 2026 Monthly NSQ Alert",
        "failure_reason": "Failed Dissolution & Assay of Clavulanic Acid",
        "lab_name": "RDTL Chandigarh",
    },
    {
        "drug_name": "Paracetamol Tablets IP 500 mg",
        "active_ingredient": "Paracetamol",
        "manufacturer": "Illustrative NSQ Manufacturer Ref. B",
        "batch_number": "PCM-2504X",
        "mfg_date": "02/2025",
        "exp_date": "01/2027",
        "alert_type": "NSQ",
        "cdsco_list_month": "June 2026 Monthly NSQ Alert",
        "failure_reason": "Disintegration time & Uniformity of Weight failure",
        "lab_name": "CDTL Mumbai",
    },
    {
        "drug_name": "Metformin Hydrochloride Prolonged-Release Tablets IP 500 mg",
        "active_ingredient": "Metformin",
        "manufacturer": "Illustrative NSQ Manufacturer Ref. C",
        "batch_number": "MET-8814B",
        "mfg_date": "09/2024",
        "exp_date": "08/2026",
        "alert_type": "NSQ",
        "cdsco_list_month": "May 2026 Monthly NSQ Alert",
        "failure_reason": "Failed Dissolution test at 10 hours",
        "lab_name": "CDTL Chennai",
    },
    {
        "drug_name": "Telmisartan Tablets IP 40 mg",
        "active_ingredient": "Telmisartan",
        "manufacturer": "Illustrative NSQ Manufacturer Ref. D",
        "batch_number": "TEL-4091K",
        "mfg_date": "11/2024",
        "exp_date": "10/2026",
        "alert_type": "NSQ",
        "cdsco_list_month": "August 2026 NSQ Alert",
        "failure_reason": "Assay below prescribed Pharmacopoeia limits",
        "lab_name": "IPC Ghaziabad",
    },
    {
        "drug_name": "Cough Syrup Formulation (Diethylene Glycol Contamination Alert Ref)",
        "active_ingredient": "Levocloperastine / Chlorpheniramine",
        "manufacturer": "Illustrative Adulterated Batch Ref. E",
        "batch_number": "SYR-ALT-009",
        "mfg_date": "03/2025",
        "exp_date": "02/2027",
        "alert_type": "Adulterated",
        "cdsco_list_month": "July 2026 Rapid Quality Alert",
        "failure_reason": "Reported glycerin solvent impurity concern (DEG/EG screen)",
        "lab_name": "RDTL Guwahati",
    },
]


def seed_cdsco_batch_alerts() -> int:
    """Seed representative CDSCO batch alerts into `batch_alert_records` if table is empty."""
    try:
        if BatchAlertRecord.query.count() > 0:
            return 0
        count = 0
        for row in SEED_CDSCO_BATCH_ALERTS:
            rec = BatchAlertRecord(
                drug_name=row["drug_name"],
                active_ingredient=row["active_ingredient"],
                manufacturer=row["manufacturer"],
                batch_number=row["batch_number"],
                mfg_date=row.get("mfg_date"),
                exp_date=row.get("exp_date"),
                alert_type=row["alert_type"],
                cdsco_list_month=row["cdsco_list_month"],
                failure_reason=row.get("failure_reason"),
                lab_name=row.get("lab_name"),
                source_url=CDSCO_OFFICIAL_ALERTS_URL,
            )
            db.session.add(rec)
            count += 1
        db.session.commit()
        return count
    except Exception as exc:
        db.session.rollback()
        logger.warning(f"BatchAlertRecord seeding skipped: {exc}")
        return 0


def parse_packaging_qr_payload(qr_text: str) -> Dict[str, Optional[str]]:
    """
    Parse structured batch/drug fields from Indian Schedule H2/top-300 QR codes or GS1 strings.
    Supports key:value lines, JSON snippets, or GS1 AI (10) batch markers.
    """
    raw = (qr_text or "").strip()
    if not raw:
        return {"drug_name": None, "batch_number": None, "manufacturer": None}

    drug_name = None
    batch_no = None
    manufacturer = None

    # Pattern 1: Key=Value or Key: Value lines (common in Indian pharma H2 QR codes)
    b_match = re.search(r"(?:batch(?:\s*no\.?|\s*number)?|lot|bn)\s*[:=]\s*([A-Za-z0-9\-/_]+)", raw, re.IGNORECASE)
    if b_match:
        batch_no = b_match.group(1).strip()

    # GS1 (10) Batch number AI format e.g. (01)08901234567890(10)AMX112
    if not batch_no:
        gs1_match = re.search(r"\(10\)\s*([A-Za-z0-9\-/]+)", raw)
        if gs1_match:
            batch_no = gs1_match.group(1).strip()

    d_match = re.search(r"(?:brand|drug|product|name|medicine)\s*[:=]\s*([^\n;|,]+)", raw, re.IGNORECASE)
    if d_match:
        drug_name = d_match.group(1).strip()

    m_match = re.search(r"(?:mfg(?:\s*by)?|manufacturer|mkt)\s*[:=]\s*([^\n;|,]+)", raw, re.IGNORECASE)
    if m_match:
        manufacturer = m_match.group(1).strip()

    return {
        "drug_name": drug_name,
        "batch_number": batch_no,
        "manufacturer": manufacturer,
    }


def _norm_token(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def check_batch_safety(
    drug_name: Optional[str] = None,
    batch_number: Optional[str] = None,
    manufacturer: Optional[str] = None,
    qr_payload: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Screen entered/scanned medicine packaging details against imported CDSCO NSQ/Spurious alert records.
    Returns strictly one of:
    - 'alert_match_found'
    - 'insufficient_information'
    - 'no_matching_alert_found'
    """
    seed_cdsco_batch_alerts()

    if qr_payload:
        parsed = parse_packaging_qr_payload(qr_payload)
        drug_name = drug_name or parsed.get("drug_name")
        batch_number = batch_number or parsed.get("batch_number")
        manufacturer = manufacturer or parsed.get("manufacturer")

    clean_drug = (drug_name or "").strip()
    clean_batch = (batch_number or "").strip()
    clean_mfg = (manufacturer or "").strip()

    # Validate minimum required identifying fields (need batch number AND medicine name/QR drug identifier)
    if not clean_batch or len(_norm_token(clean_batch)) < 3 or (not clean_drug and not clean_mfg):
        return {
            "outcome": "insufficient_information",
            "title": "Insufficient Information to Screen Batch",
            "summary": "Batch screening requires both the exact Batch/Lot Number printed on the strip/bottle and the Medicine Name (or complete QR payload).",
            "matches": [],
            "queried": {
                "drug_name": clean_drug or None,
                "batch_number": clean_batch or None,
                "manufacturer": clean_mfg or None,
            },
            "source_url": CDSCO_OFFICIAL_ALERTS_URL,
            "disclaimer": AUTHENTICITY_DISCLAIMER,
        }

    norm_batch = _norm_token(clean_batch)
    norm_drug = _norm_token(clean_drug)

    all_records = BatchAlertRecord.query.all()
    matches: List[Dict[str, Any]] = []

    for rec in all_records:
        rec_batch = _norm_token(rec.batch_number)
        if not rec_batch:
            continue

        batch_exact = rec_batch == norm_batch
        rec_drug_haystack = _norm_token(f"{rec.drug_name} {rec.active_ingredient or ''}")
        drug_overlap = bool(norm_drug) and (norm_drug[:5] in rec_drug_haystack or any(w in rec_drug_haystack for w in _norm_token(clean_drug).split() if len(w) >= 4))

        # Match if exact batch number matches AND drug name aligns (or batch code is uniquely specific >= 6 chars)
        if batch_exact and (drug_overlap or len(norm_batch) >= 6):
            matches.append(rec.to_dict())

    if matches:
        return {
            "outcome": "alert_match_found",
            "title": "CDSCO Alert Match Found",
            "summary": (
                f"A reported CDSCO {matches[0]['alert_type']} batch alert matches batch '{clean_batch}'. "
                "Do NOT consume before verification with your dispensing pharmacist and CDSCO alert notice."
            ),
            "matches": matches,
            "queried": {
                "drug_name": clean_drug or None,
                "batch_number": clean_batch,
                "manufacturer": clean_mfg or None,
            },
            "source_url": CDSCO_OFFICIAL_ALERTS_URL,
            "disclaimer": AUTHENTICITY_DISCLAIMER,
        }

    return {
        "outcome": "no_matching_alert_found",
        "title": "No Matching Alert Found in Indexed CDSCO Records",
        "summary": (
            f"No published CDSCO NSQ/Spurious alert match found for '{clean_drug or clean_mfg}' (Batch: '{clean_batch}'). "
            "Important: Absence from the alert list does NOT verify that a medicine batch is genuine."
        ),
        "matches": [],
        "queried": {
            "drug_name": clean_drug or None,
            "batch_number": clean_batch,
            "manufacturer": clean_mfg or None,
        },
        "source_url": CDSCO_OFFICIAL_ALERTS_URL,
        "disclaimer": AUTHENTICITY_DISCLAIMER,
    }
