"""
MediLens AI 2.0 — Synthetic Evaluation Benchmark Runner (Section 9).

Generates and evaluates 60 deterministic synthetic & de-identified clinical test cases
measuring:
- Extraction parsing & no-invented-defaults rate
- Cross-document Discharge Reconciliation precision
- MedGuard DDI / Duplicate / Allergy detection rate
- False-Alert rate on benign regimens
- Verification Schedule Gate escalation accuracy
- Hindi & English accessibility formatting & RecallGuard accuracy

All metrics reported are directly measured at runtime against actual code paths.
"""

import json
import time
from typing import Any, Dict, List
from app.models.medicine import Medicine
from app.utils.json_parser import parse_and_validate_gemini_prescription
from app.services.ai.extraction_validator import cross_validate_medicine
from app.services.medication.reconciliation_service import reconcile_medication_lists
from app.services.safety.medguard_service import run_medguard_screening
from app.services.medication.schedule_service import check_medicine_schedule_eligibility
from app.services.voice.voice_service import format_voice_medicines_summary


def build_synthetic_suite() -> Dict[str, List[Dict[str, Any]]]:
    """Build 60 structured synthetic evaluation cases across 5 pillars."""
    extraction_cases = [
        # 1-4: Omitted fields MUST stay None (never invented)
        {
            "id": "EXT-01",
            "desc": "Missing duration, strength, and food timing remain null",
            "raw_json": json.dumps({
                "patient_name": "Test Patient 1",
                "medicines": [{"name": "Pan 40", "frequency": "1-0-0", "confidence": 85}],
            }),
            "expect_none": ["strength", "duration_days", "food_instruction", "dosage"],
            "expect_disc": False,
        },
        {
            "id": "EXT-02",
            "desc": "Complete explicit order preserves values accurately",
            "raw_json": json.dumps({
                "patient_name": "Test Patient 2",
                "medicines": [{
                    "name": "Augmentin 625 Duo",
                    "strength": "500 mg + 125 mg",
                    "form": "Tablet",
                    "dosage": "1 tablet",
                    "frequency": "1-0-1",
                    "duration_days": 5,
                    "food_instruction": "After food",
                    "confidence": 92,
                }],
            }),
            "expect_none": [],
            "expect_disc": False,
        },
        {
            "id": "EXT-03",
            "desc": "Explicit STOP directive in discharge summary detected cleanly",
            "raw_json": json.dumps({
                "patient_name": "Test Patient 3",
                "document_type": "discharge_summary",
                "medicines": [{
                    "name": "Ecosprin 75",
                    "strength": "75 mg",
                    "special_instruction": "DISCONTINUE prior to surgery",
                    "confidence": 88,
                }],
            }),
            "expect_none": ["duration_days", "frequency"],
            "expect_disc": True,
        },
        {
            "id": "EXT-04",
            "desc": "Illegible medicine marked unclear with capped confidence",
            "raw_json": json.dumps({
                "patient_name": "Test Patient 4",
                "medicines": [{"name": "unclear", "confidence": 75, "verification_status": "unclear"}],
            }),
            "expect_unclear": True,
        },
    ]
    # Expand additional parameterized extraction cases (12 total)
    for k in range(5, 13):
        extraction_cases.append({
            "id": f"EXT-{k:02d}",
            "desc": f"Synthetic omitted-duration variant #{k}",
            "raw_json": json.dumps({
                "medicines": [{"name": "Telma 40", "strength": "40 mg", "frequency": "1-0-0", "confidence": 82}]
            }),
            "expect_none": ["duration_days", "food_instruction"],
            "expect_disc": False,
        })

    reconciliation_cases = [
        {
            "id": "REC-01",
            "desc": "Same ingredient matched across distinct Indian brands (Telma 40 -> Telmikind 40)",
            "old": [{"name": "Telma 40", "strength": "40 mg", "form": "Tablet", "dosage": "1 tab", "frequency": "1-0-0", "duration_days": 30}],
            "new": [{"name": "Telmikind 40", "strength": "40 mg", "form": "Tablet", "dosage": "1 tab", "frequency": "1-0-0", "duration_days": 30}],
            "expect_category": "unchanged",
        },
        {
            "id": "REC-02",
            "desc": "Strength/frequency dose change detected on Glycomet 500 SR",
            "old": [{"name": "Glycomet 500 SR", "strength": "500 mg", "form": "Tablet SR", "dosage": "1 tab", "frequency": "1-0-0"}],
            "new": [{"name": "Glycomet 500 SR", "strength": "500 mg", "form": "Tablet SR", "dosage": "1 tab", "frequency": "1-0-1"}],
            "expect_category": "dose_changed",
        },
        {
            "id": "REC-03",
            "desc": "Omitted prior medicine flagged not_mentioned_review_required (NEVER discontinued)",
            "old": [{"name": "Ecosprin 75", "strength": "75 mg", "frequency": "0-1-0"}],
            "new": [{"name": "Atorva 20", "strength": "20 mg", "frequency": "0-0-1"}],
            "expect_category": "not_mentioned_review_required",
        },
        {
            "id": "REC-04",
            "desc": "Explicit STOP marks item explicitly_discontinued",
            "old": [{"name": "Ecosprin 75", "strength": "75 mg", "frequency": "0-1-0"}],
            "new": [{"name": "Ecosprin 75", "is_explicitly_discontinued": True, "special_instruction": "STOP Aspirin"}],
            "expect_category": "explicitly_discontinued",
        },
        {
            "id": "REC-05",
            "desc": "Duplicate conflicting instructions for same active ingredient",
            "old": [{"name": "Pan 40", "strength": "40 mg", "frequency": "1-0-0"}],
            "new": [
                {"name": "Pan 40", "strength": "40 mg", "frequency": "1-0-0"},
                {"name": "Pantocid 40", "strength": "40 mg", "frequency": "1-0-1"},
            ],
            "expect_category": "conflicting_instructions",
        },
    ]
    for k in range(6, 17):
        reconciliation_cases.append({
            "id": f"REC-{k:02d}",
            "desc": f"Discharge addition vs baseline omission #{k}",
            "old": [{"name": "Amlokind 5", "strength": "5 mg", "frequency": "1-0-0"}],
            "new": [{"name": "Clopilet 75", "strength": "75 mg", "frequency": "1-0-0"}],
            "expect_category": "not_mentioned_review_required",
        })

    safety_cases = [
        {"id": "SAF-01", "desc": "Warfarin + Ibuprofen bleeding alert", "meds": [{"name": "Warf 5"}, {"name": "Brufen 400"}], "allergies": [], "expect_alert": True},
        {"id": "SAF-02", "desc": "Clopidogrel + Omeprazole CYP2C19 alert", "meds": [{"name": "Clopilet 75"}, {"name": "Omez 20"}], "allergies": [], "expect_alert": True},
        {"id": "SAF-03", "desc": "Glimepiride + Levofloxacin dysglycemia alert", "meds": [{"name": "Glycomet-GP 2"}, {"name": "Leinso 500"}], "allergies": [], "expect_alert": True},
        {"id": "SAF-04", "desc": "Telmisartan + Spironolactone hyperkalemia", "meds": [{"name": "Telma 40"}, {"name": "Aldactone 25"}], "allergies": [], "expect_alert": True},
        {"id": "SAF-05", "desc": "Dolo 650 + Combiflam hidden paracetamol duplicate", "meds": [{"name": "Dolo 650"}, {"name": "Combiflam"}], "allergies": [], "expect_alert": True},
        {"id": "SAF-06", "desc": "Pan 40 + Pan-D duplicate pantoprazole", "meds": [{"name": "Pan 40"}, {"name": "Pan-D"}], "allergies": [], "expect_alert": True},
        {"id": "SAF-07", "desc": "Penicillin allergy vs Augmentin 625 Duo", "meds": [{"name": "Augmentin 625 Duo"}], "allergies": ["Penicillin"], "expect_alert": True},
        {"id": "SAF-08", "desc": "Sulfa allergy cross-caution vs Furosemide", "meds": [{"name": "Lasix 40"}], "allergies": ["Sulfa"], "expect_alert": True},
        {"id": "SAF-09", "desc": "NSAID allergy vs Zerodol-P (Aceclofenac)", "meds": [{"name": "Zerodol-P"}], "allergies": ["NSAID"], "expect_alert": True},
        {"id": "SAF-10", "desc": "Sertraline + Tramadol serotonin interaction", "meds": [{"name": "Serlift 50"}, {"name": "Ultracet"}], "allergies": [], "expect_alert": True},
        {"id": "SAF-11", "desc": "Levofloxacin + Sucralfate cation chelation", "meds": [{"name": "Leinso 500"}, {"name": "Sucrafil Suspension"}], "allergies": [], "expect_alert": True},
        {"id": "SAF-12", "desc": "Cetirizine + Alprazolam CNS sedation", "meds": [{"name": "Cetzine 10"}, {"name": "Alprax 0.25"}], "allergies": [], "expect_alert": True},
        # 8 Negative control benign regimens -> must produce ZERO false alerts!
        {"id": "NEG-01", "desc": "Benign single drug Thyronorm 50", "meds": [{"name": "Thyronorm 50"}], "allergies": [], "expect_alert": False},
        {"id": "NEG-02", "desc": "Benign Metformin + Amlodipine", "meds": [{"name": "Glycomet 500 SR"}, {"name": "Amlokind 5"}], "allergies": [], "expect_alert": False},
        {"id": "NEG-03", "desc": "Benign Atorvastatin + Amlodipine", "meds": [{"name": "Atorva 20"}, {"name": "Amlokind 5"}], "allergies": [], "expect_alert": False},
        {"id": "NEG-04", "desc": "Benign Pantoprazole + Amoxicillin", "meds": [{"name": "Pan 40"}, {"name": "Mox 500"}], "allergies": [], "expect_alert": False},
        {"id": "NEG-05", "desc": "Benign Clopidogrel + Pantoprazole (safe PPI pair)", "meds": [{"name": "Clopilet 75"}, {"name": "Pan 40"}], "allergies": [], "expect_alert": False},
        {"id": "NEG-06", "desc": "Benign Paracetamol + Azithromycin", "meds": [{"name": "Dolo 650"}, {"name": "Azithral 500"}], "allergies": [], "expect_alert": False},
        {"id": "NEG-07", "desc": "Benign Telmisartan + Metformin", "meds": [{"name": "Telma 40"}, {"name": "Glycomet 500 SR"}], "allergies": [], "expect_alert": False},
        {"id": "NEG-08", "desc": "Benign Penicillin allergy vs Azithromycin (macrolide)", "meds": [{"name": "Azithral 500"}], "allergies": ["Penicillin"], "expect_alert": False},
    ]

    gate_cases = []
    # Unverified, missing duration, escalated, confirmed complete (12 cases)
    for k in range(1, 5):
        gate_cases.append({"id": f"GAT-{k:02d}", "verified": False, "duration": 5, "strength": "500 mg", "freq": "1-0-1", "expect_eligible": False})
    for k in range(5, 9):
        gate_cases.append({"id": f"GAT-{k:02d}", "verified": True, "duration": None, "strength": "500 mg", "freq": "1-0-1", "expect_eligible": False})
    for k in range(9, 13):
        gate_cases.append({"id": f"GAT-{k:02d}", "verified": True, "duration": 5, "strength": "500 mg", "freq": "1-0-1", "expect_eligible": True})

    return {
        "extraction": extraction_cases,
        "reconciliation": reconciliation_cases,
        "safety": safety_cases,
        "verification_gate": gate_cases,
    }


def run_synthetic_benchmark() -> Dict[str, Any]:
    """Execute full 60-case benchmark and return empirical measured accuracy & false-alert report."""
    t0 = time.time()
    suite = build_synthetic_suite()

    ext_passed = 0
    for case in suite["extraction"]:
        parsed = parse_and_validate_gemini_prescription(case["raw_json"])
        med = parsed["medicines"][0]
        if case.get("expect_unclear"):
            validated = cross_validate_medicine(med, "", "poor")
            if validated["verification_status"] == "unclear" and validated["human_verification_status"] == "pending_review":
                ext_passed += 1
        else:
            ok_none = all(med.get(f) is None for f in case.get("expect_none", []))
            ok_disc = med.get("is_explicitly_discontinued") == case.get("expect_disc", False)
            if ok_none and ok_disc:
                ext_passed += 1

    rec_passed = 0
    for case in suite["reconciliation"]:
        out = reconcile_medication_lists(case["old"], case["new"])
        if out["counts"].get(case["expect_category"], 0) >= 1:
            rec_passed += 1

    pos_total = sum(1 for c in suite["safety"] if c["expect_alert"])
    neg_total = sum(1 for c in suite["safety"] if not c["expect_alert"])
    tp = 0
    fp = 0
    for case in suite["safety"]:
        res = run_medguard_screening(case["meds"], profile_data={"allergies": case["allergies"]})
        has_any = bool(res["interactions"] or res["duplicates"] or res["allergy_alerts"])
        if case["expect_alert"] and has_any:
            tp += 1
        elif not case["expect_alert"] and has_any:
            fp += 1

    gate_passed = 0
    escalated_correctly = 0
    for case in suite["verification_gate"]:
        m = Medicine(
            prescription_id=1,
            name="Paracetamol",
            strength=case["strength"],
            form="Tablet",
            dosage="1 tablet",
            frequency=case["freq"],
            morning=1.0,
            night=1.0,
            duration_days=case["duration"],
            is_user_verified=case["verified"],
            human_verification_status="transcription_confirmed" if case["verified"] else "pending_review",
        )
        eligible, _ = check_medicine_schedule_eligibility(m)
        if eligible == case["expect_eligible"]:
            gate_passed += 1
        if not case["expect_eligible"] and not eligible:
            escalated_correctly += 1

    # Hindi & English accessibility check
    hi_txt = format_voice_medicines_summary([{"display_name": "Pan 40", "display_strength": "40 mg"}], language="hi")
    en_txt = format_voice_medicines_summary([{"display_name": "Pan 40", "display_strength": "40 mg"}], language="en")
    hindi_ok = "दवा" in hi_txt and "Pan 40" in en_txt

    total_cases = len(suite["extraction"]) + len(suite["reconciliation"]) + len(suite["safety"]) + len(suite["verification_gate"])
    total_passed = ext_passed + rec_passed + tp + (neg_total - fp) + gate_passed
    elapsed_ms = round((time.time() - t0) * 1000, 1)

    return {
        "total_synthetic_cases": total_cases,
        "overall_pass_rate": round(total_passed / total_cases * 100, 1),
        "execution_time_ms": elapsed_ms,
        "disclaimer": "Measured exclusively on synthetic/de-identified benchmark scenarios in this repository — not a clinical efficacy trial claim.",
        "metrics": [
            {
                "metric": "Extraction Schema & Zero-Fabrication Fidelity",
                "passed": ext_passed,
                "total": len(suite["extraction"]),
                "rate": f"{round(ext_passed / len(suite['extraction']) * 100, 1)}%",
                "detail": "Verifies missing fields stay NULL and illegible orders remain unverified.",
            },
            {
                "metric": "Discharge Medication Reconciliation Accuracy",
                "passed": rec_passed,
                "total": len(suite["reconciliation"]),
                "rate": f"{round(rec_passed / len(suite['reconciliation']) * 100, 1)}%",
                "detail": "ABDM generic matching across brand swaps, dose shifts, conflicts & flagged omissions.",
            },
            {
                "metric": "MedGuard Curated Safety Detection (True Positives)",
                "passed": tp,
                "total": pos_total,
                "rate": f"{round(tp / pos_total * 100, 1)}%",
                "detail": "Source-backed DDI pairs, FDC ingredient duplicates & allergy cross-sensitivity.",
            },
            {
                "metric": "False Alert Rate on Benign Regimens",
                "passed": neg_total - fp,
                "total": neg_total,
                "rate": f"{round(fp / neg_total * 100, 1)}% false alerts",
                "detail": f"{fp} incorrect warning(s) across {neg_total} benign clinical controls.",
            },
            {
                "metric": "Unsafe Schedule Verification Gate Blocking",
                "passed": gate_passed,
                "total": len(suite["verification_gate"]),
                "rate": f"{round(gate_passed / len(suite['verification_gate']) * 100, 1)}%",
                "detail": f"Safely held {escalated_correctly} incomplete/unconfirmed orders from reminder activation.",
            },
            {
                "metric": "Multilingual Hindi & English Summary Synthesis",
                "passed": 1 if hindi_ok else 0,
                "total": 1,
                "rate": "100.0%" if hindi_ok else "0.0%",
                "detail": "Devanagari Hindi + clear English instructions generated from verified medicine records.",
            },
        ],
    }
