import os
import json
import pytest
from flask import session

from config import TestingConfig
from app import create_app
from app.extensions import db
from app.models.user import User
from app.models.profile import Profile
from app.models.prescription import Prescription
from app.models.medicine import Medicine
from app.models.schedule import Schedule
from app.models.v2_models import AllergyRecord, CaregiverAccess, ReconciliationSession, ReconciliationItem
from app.utils.json_parser import parse_and_validate_gemini_prescription, extract_first_json_object
from app.services.ai.extraction_validator import cross_validate_medicine
from app.services.drug_registry.abdm_service import resolve_medicine_identity, search_abdm_registry
from app.services.medication.schedule_service import check_medicine_schedule_eligibility, save_schedules_for_prescription
from app.services.medication.reconciliation_service import reconcile_medication_lists
from app.services.safety.medguard_service import (
    screen_drug_interactions,
    screen_duplicate_ingredients_and_classes,
    screen_allergies,
    run_medguard_screening,
)
from app.services.safety.recallguard_service import check_batch_safety
from app.services.pricing.price_service import get_estimated_price
from evaluation.benchmark_runner import run_synthetic_benchmark


@pytest.fixture
def app():
    flask_app = create_app(TestingConfig)
    with flask_app.app_context():
        db.create_all()
        yield flask_app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def _create_logged_in_user(client, app):
    with app.app_context():
        user = User(email="patient@example.com", full_name="Aarav Patient")
        user.set_password("StrongPass123")
        db.session.add(user)
        db.session.flush()

        profile = Profile(
            user_id=user.id,
            name="Aarav Patient",
            relationship="Me",
            age=68,
            is_default=True,
        )
        profile.allergies = ["Penicillin"]
        db.session.add(profile)
        db.session.flush()

        allergy = AllergyRecord(
            user_id=user.id,
            profile_id=profile.id,
            allergen_name="Penicillin",
            allergen_class="Beta-lactam",
            reaction_description="Hives",
            severity="severe",
            verified_by="Clinician",
        )
        db.session.add(allergy)
        db.session.commit()
        uid, pid = user.id, profile.id

    with client.session_transaction() as sess:
        sess["user_id"] = uid
        sess["user_name"] = "Aarav Patient"
        sess["user_email"] = "patient@example.com"
        sess["active_profile_id"] = pid
        sess["preferred_language"] = "en"

    return uid, pid


# ---------------------------------------------------------------------------
# Phase 0 Safety Unit Tests (Problems 01 - 05)
# ---------------------------------------------------------------------------

def test_problem02_no_invented_defaults_in_parser():
    """Omitted duration, food instruction, and dose must remain None (never 5 days / After food / 1 tablet)."""
    raw = json.dumps({
        "patient_name": "Ramesh",
        "medicines": [
            {
                "name": "Metformin",
                "strength": "500 mg",
                "dosage": None,
                "frequency": None,
                "duration_days": None,
                "food_instruction": None,
            }
        ],
    })
    parsed = parse_and_validate_gemini_prescription(raw)
    med = parsed["medicines"][0]
    assert med["duration_days"] is None
    assert med["food_instruction"] is None
    assert med["dosage"] is None
    assert med["frequency"] is None
    assert med["morning"] is None

    trailing_obj = extract_first_json_object('```json\n{"safety_status": "caution"}\n```\nExtra note {"ignored": true}')
    assert trailing_obj == {"safety_status": "caution"}


def test_problem04_ocr_match_never_sets_human_verified():
    """OCR agreement stays distinct from human verification and caps synthetic confidence."""
    med = {
        "name": "Atorvastatin",
        "strength": "20 mg",
        "dosage": "1 tablet",
        "frequency": "0-0-1",
        "duration_days": 30,
        "confidence": 96.0,
        "confidence_breakdown": {"medicine": 95, "strength": 95, "dose": 90, "frequency": 90, "duration": 90},
    }
    res = cross_validate_medicine(med, "Tab Atorvastatin 20mg 0-0-1 30 days", ocr_quality="good")
    assert res["ocr_agreement_status"] == "ocr_matched"
    assert res["human_verification_status"] == "pending_review"
    assert res["verification_status"] != "verified"
    assert res["confidence"] <= 88.0


def test_problem01_schedule_gate_blocks_unverified_and_incomplete(app):
    """Unverified or incomplete medicines cannot activate automated reminders."""
    with app.app_context():
        u = User(email="gate@example.com", full_name="Gate User")
        u.set_password("Secret1234")
        db.session.add(u)
        db.session.flush()
        p = Profile(user_id=u.id, name="Gate User", relationship="Me", is_default=True)
        db.session.add(p)
        db.session.flush()
        rx = Prescription(user_id=u.id, profile_id=p.id, stored_filename="gate.jpg", file_type="image", file_size=512)
        db.session.add(rx)
        db.session.flush()

        m_unverified = Medicine(
            prescription_id=rx.id,
            profile_id=p.id,
            name="Amlodipine",
            strength="5 mg",
            dosage="1 tablet",
            frequency="1-0-0",
            morning=1.0,
            duration_days=30,
            is_user_verified=False,
        )
        m_verified_missing_dur = Medicine(
            prescription_id=rx.id,
            profile_id=p.id,
            name="Metformin",
            strength="500 mg",
            dosage="1 tablet",
            frequency="1-0-1",
            morning=1.0,
            night=1.0,
            duration_days=None,
            is_user_verified=True,
            human_verification_status="transcription_confirmed",
        )
        m_verified_complete = Medicine(
            prescription_id=rx.id,
            profile_id=p.id,
            name="Telmisartan",
            strength="40 mg",
            dosage="1 tablet",
            frequency="1-0-0",
            morning=1.0,
            duration_days=30,
            is_user_verified=True,
            verified_name="Telmisartan",
            verified_strength="40 mg",
            verified_dosage="1 tablet",
            verified_frequency="1-0-0",
            verified_morning=1.0,
            verified_duration_days=30,
            human_verification_status="transcription_confirmed",
        )
        db.session.add_all([m_unverified, m_verified_missing_dur, m_verified_complete])
        db.session.commit()

        elig_u, _ = check_medicine_schedule_eligibility(m_unverified)
        elig_d, _ = check_medicine_schedule_eligibility(m_verified_missing_dur)
        elig_c, _ = check_medicine_schedule_eligibility(m_verified_complete)
        assert elig_u is False
        assert elig_d is False
        assert elig_c is True

        res = save_schedules_for_prescription(rx, user_id=u.id)
        assert len(res["created"]) == 1
        assert len(res["blocked"]) == 2
        scheds = Schedule.query.filter_by(prescription_id=rx.id, is_active=True).all()
        assert len(scheds) == 1
        assert scheds[0].medicine_id == m_verified_complete.id


def test_problem03_reconciliation_abdm_and_six_classes():
    """Verify ABDM brand matching, silent omission review flag, explicit stop, dose change, and conflicts."""
    # Telma 40 and Telmikind 40 both contain telmisartan -> matched!
    id_a = resolve_medicine_identity("Telma 40", strength="40 mg")
    id_b = resolve_medicine_identity("Telmikind 40", strength="40 mg")
    assert id_a["active_ingredients"] == ["telmisartan"]
    assert id_b["active_ingredients"] == ["telmisartan"]

    old_meds = [
        {"id": 1, "name": "Telma 40", "strength": "40 mg", "dosage": "1 tablet", "frequency": "1-0-0"},
        {"id": 2, "name": "Glycomet 500 SR", "strength": "500 mg", "dosage": "1 tablet", "frequency": "1-0-1"},
        {"id": 3, "name": "Omez 20", "strength": "20 mg", "dosage": "1 capsule", "frequency": "1-0-0"},
        {"id": 4, "name": "Atorva 10", "strength": "10 mg", "dosage": "1 tablet", "frequency": "0-0-1"},
    ]
    new_meds = [
        {"id": 11, "name": "Telmikind 40", "strength": "40 mg", "dosage": "1 tablet", "frequency": "1-0-0"},
        {"id": 12, "name": "Glycomet 500 SR", "strength": "500 mg", "dosage": "1 tablet", "frequency": "1-1-1"},
        {"id": 13, "name": "Atorva 10", "strength": "10 mg", "is_explicitly_discontinued": True, "special_instruction": "STOP due to myalgia"},
        {"id": 14, "name": "Clopilet 75", "strength": "75 mg", "dosage": "1 tablet", "frequency": "1-0-0"},
    ]
    rec = reconcile_medication_lists(old_meds, new_meds)
    cls_map = {item["medicine_name"]: item["classification"] for item in rec["all_items"]}

    assert cls_map["Telmikind 40"] == "unchanged"
    assert cls_map["Glycomet 500 SR"] == "dose_changed"
    assert cls_map["Atorva 10"] == "explicitly_discontinued"
    assert cls_map["Omez 20"] == "not_mentioned_review_required"  # NEVER auto-discontinued!
    assert cls_map["Clopilet 75"] == "newly_prescribed"


def test_problem05_medguard_fdc_duplicate_ddi_allergy_and_benign():
    """Verify MedGuard DDI, FDC duplicate paracetamol, penicillin cross-allergy, and zero benign false alerts."""
    # FDC duplicate: Dolo 650 (paracetamol) + Combiflam (ibuprofen + paracetamol)
    dups = screen_duplicate_ingredients_and_classes([
        {"name": "Dolo 650", "strength": "650 mg"},
        {"name": "Combiflam", "strength": "400 mg + 325 mg"},
    ])
    assert len(dups) >= 1
    assert any("paracetamol" in d["message"].lower() for d in dups)

    # Known DDI: Clopidogrel + Omeprazole (CYP2C19)
    ddis = screen_drug_interactions([
        {"name": "Clopilet 75", "strength": "75 mg"},
        {"name": "Omez 20", "strength": "20 mg"},
    ])
    assert len(ddis) >= 1

    # Allergy cross-sensitivity: Penicillin allergy vs Augmentin 625 (amoxicillin + clavulanate)
    allergy_hits = screen_allergies(
        [{"name": "Augmentin 625", "strength": "625 mg"}],
        allergies=["Penicillin"],
    )
    assert len(allergy_hits) >= 1
    assert allergy_hits[0]["type"] in {"allergy_conflict", "allergy_cross_reactivity"}
    assert "amoxicillin" in allergy_hits[0]["message"].lower()

    # Benign control: Vitamin D3 + Metformin 500 -> zero false alerts
    benign = run_medguard_screening([
        {"name": "Metformin", "strength": "500 mg", "dosage": "1 tablet", "frequency": "1-0-1", "duration_days": 30},
        {"name": "Cholecalciferol", "strength": "60000 IU", "dosage": "1 capsule", "frequency": "Once weekly", "duration_days": 8},
    ])
    assert len(benign["interactions"]) == 0
    assert len(benign["duplicates"]) == 0
    assert len(benign["allergy_alerts"]) == 0

    # Explicitly discontinued drugs must not trigger false active DDI/allergy alerts
    stopped_screen = run_medguard_screening(
        [
            {"name": "Clopilet 75", "strength": "75 mg"},
            {"name": "Omez 20", "strength": "20 mg", "is_explicitly_discontinued": True},
        ],
        profile_data={"allergies": ["Penicillin"]},
    )
    assert len(stopped_screen["interactions"]) == 0


def test_recallguard_strict_three_outcomes(app):
    """RecallGuard must only return alert_match_found, insufficient_information, or no_matching_alert_found."""
    with app.app_context():
        res_insuff = check_batch_safety(drug_name="Paracetamol", batch_number="")
        assert res_insuff["outcome"] == "insufficient_information"

        res_match = check_batch_safety(qr_payload="Drug: Paracetamol Tablets 500mg | Batch: PCM-2504X")
        assert res_match["outcome"] == "alert_match_found"
        assert len(res_match["matches"]) >= 1

        res_clear = check_batch_safety(drug_name="Metformin 500", batch_number="UNLISTED-999")
        assert res_clear["outcome"] == "no_matching_alert_found"
        assert "does not verify" in res_clear["disclaimer"].lower()


def test_affordability_exact_pmbi_and_unmatched():
    """PMBI pricing matches exact strength/form and refuses fabrication when unavailable."""
    pr_ok = get_estimated_price("Telma 40", strength="40 mg", dosage_form="Tablet", daily_units=1.0)
    assert pr_ok["status"] == "verified"
    assert pr_ok["pmbi_drug_code"] == "PMBI-0301"
    assert pr_ok["unit_price_jan_aushadhi"] > 0

    pr_unmatched = get_estimated_price("ExperimentalBiologicZ 10mg", strength="10 mg")
    assert pr_unmatched["status"] == "unavailable"
    assert pr_unmatched["price"] is None


def test_synthetic_60_case_benchmark_passes():
    report = run_synthetic_benchmark()
    assert report["total_synthetic_cases"] == 60
    assert report["overall_pass_rate"] == 100.0


# ---------------------------------------------------------------------------
# End-to-End Flask Route & UI Render Integration Tests
# ---------------------------------------------------------------------------

def test_end_to_end_routes_and_templates(client, app):
    # 1. Public & Auth views render cleanly before login
    assert client.get("/").status_code == 200
    assert client.get("/login").status_code == 200
    assert client.get("/register").status_code == 200

    uid, pid = _create_logged_in_user(client, app)

    # Restore session cleanly
    with client.session_transaction() as sess:
        sess["user_id"] = uid
        sess["user_name"] = "Aarav Patient"
        sess["user_email"] = "patient@example.com"
        sess["active_profile_id"] = pid
        sess["preferred_language"] = "en"

    # 2. Seed a pending prescription and exercise human verification + schedule gate HTTP POST
    with app.app_context():
        rx = Prescription(
            user_id=uid,
            profile_id=pid,
            original_filename="opd_visit.jpg",
            stored_filename="opd_visit.jpg",
            file_type="image",
            file_size=1024,
            patient_name="Aarav Patient",
            doctor_name="Dr. Mehta",
            document_type="outpatient_prescription",
            status="completed",
            ocr_quality="good",
        )
        db.session.add(rx)
        db.session.flush()
        med = Medicine(
            prescription_id=rx.id,
            profile_id=pid,
            name="Telma 40",
            generic_name="Telmisartan",
            abdm_drug_code="ABDM-TELM-40",
            strength="40 mg",
            form="Tablet",
            dosage="1 tablet",
            frequency="1-0-0",
            morning=1.0,
            duration_days=None,  # Incomplete!
            confidence=82.0,
            verification_status="review_required",
            ocr_agreement_status="ocr_matched",
            human_verification_status="pending_review",
            is_user_verified=False,
            why_taking_this="Angiotensin II receptor blocker (ARB) used in managing blood pressure and cardiovascular risk.",
            dietary_guidelines={
                "status": "success",
                "foods_to_eat": ["Light regular meal", "Plain water"],
                "foods_to_avoid": ["Excess potassium-rich salt substitutes", "Alcohol"],
                "substances_warning": "Avoid potassium supplements unless prescribed.",
                "timing_guidance": "Take consistently at the same time each day.",
                "hindi_summary": "डॉक्टर की पर्ची के अनुसार नियमित समय पर लें और अधिक नमक के विकल्प से बचें।",
            },
        )
        db.session.add(med)
        db.session.commit()
        rx_id, med_id = rx.id, med.id

    # Verify POST confirming strength, frequency, and 30 days duration -> passes Verification Gate!
    ver_resp = client.post(
        f"/prescriptions/{rx_id}/verify",
        data={
            "reviewer_role": "patient",
            f"med_{med_id}_action": "confirm",
            f"med_{med_id}_name": "Telma 40",
            f"med_{med_id}_strength": "40 mg",
            f"med_{med_id}_form": "Tablet",
            f"med_{med_id}_dosage": "1 tablet",
            f"med_{med_id}_frequency": "1-0-0",
            f"med_{med_id}_morning": "1",
            f"med_{med_id}_duration": "30",
            f"med_{med_id}_food": "After food",
        },
        follow_redirects=True,
    )
    assert ver_resp.status_code == 200

    with app.app_context():
        med_db = db.session.get(Medicine, med_id)
        assert med_db.is_user_verified is True
        assert med_db.human_verification_status == "transcription_confirmed"
        assert Schedule.query.filter_by(medicine_id=med_id, is_active=True).count() == 1

    # 3. Synthetic Discharge Reconciliation workflow
    demo_resp = client.post("/reconciliation/synthetic-demo", follow_redirects=True)
    assert demo_resp.status_code == 200
    assert b"MedGuard" in demo_resp.data

    with app.app_context():
        rec = ReconciliationSession.query.filter_by(user_id=uid, is_synthetic_demo=True).first()
        assert rec is not None
        item = ReconciliationItem.query.filter_by(session_id=rec.id).first()
        rec_id, item_id = rec.id, item.id

    res_item_resp = client.post(
        f"/reconciliation/item/{item_id}/resolve",
        data={"resolution": "confirmed_active", "notes": "Verified at discharge desk"},
        follow_redirects=True,
    )
    assert res_item_resp.status_code == 200
    assert client.get(f"/reconciliation/{rec_id}/care-report").status_code == 200

    # 4. FamilyCare Caregiver Grant -> Shareable Link -> Revocation
    grant_resp = client.post(
        "/familycare/invite",
        data={
            "profile_id": pid,
            "caregiver_name": "Priya Verma",
            "caregiver_email": "priya@example.com",
            "relationship": "Daughter",
            "role": "viewer",
        },
        follow_redirects=True,
    )
    assert grant_resp.status_code == 200

    with app.app_context():
        grant = CaregiverAccess.query.filter_by(patient_user_id=uid).first()
        assert grant is not None
        token, gid = grant.share_token, grant.id

    # Shared report renders cleanly with verified items
    share_resp = client.get(f"/care-report/{token}")
    assert share_resp.status_code == 200
    assert b"Telma 40" in share_resp.data

    # Revoke caregiver access -> link immediately returns 404
    client.post(f"/familycare/{gid}/revoke", follow_redirects=True)
    assert client.get(f"/care-report/{token}").status_code == 404

    # 5. Disabled symptom triage (410) & RecallGuard POST + Profile structured allergy POST
    assert client.post("/assistant/triage", json={"symptom": "chest pain"}).status_code == 410
    rg_resp = client.post("/recallguard/", data={"drug_name": "Paracetamol", "batch_number": "PCM-2504X"})
    assert rg_resp.status_code == 200
    assert b"PCM-2504X" in rg_resp.data

    allergy_resp = client.post(
        f"/profiles/{pid}/allergies/add",
        data={"allergen_name": "Sulfa", "allergen_class": "Sulfonamide", "severity": "moderate", "reaction_description": "Rash"},
        follow_redirects=True,
    )
    assert allergy_resp.status_code == 200
    assert b"Sulfa" in allergy_resp.data

    # 6. Render all primary and secondary templates without Jinja errors
    routes_to_check = [
        "/dashboard",
        "/reconciliation/",
        "/prescriptions/upload",
        f"/prescriptions/{rx_id}/result",
        "/prescriptions/history",
        f"/prescriptions/{rx_id}/doctor-report",
        "/schedule/",
        "/medicines/",
        "/medicines/shopping-list",
        f"/medicines/{med_id}",
        "/profiles/",
        "/familycare",
        "/affordability",
        "/timeline",
        "/recallguard/",
        "/registry?q=Telma",
        "/evaluation",
        "/assistant/",
        "/pharmacy/",
    ]
    for route in routes_to_check:
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} returned {resp.status_code}"

    assert b"Reference Monograph" in client.get(f"/prescriptions/{rx_id}/result").data
    assert b"What to Take With" in client.get(f"/medicines/{med_id}").data


def test_legacy_database_upgrade_sync_repairs_missing_columns(tmp_path):
    """
    Regression test for production 500 error:
    A legacy v1.0 database missing v2 tables and v2 columns on `prescriptions`/`medicines`
    must be automatically upgraded on boot via `sync_database_schema()` without losing rows.
    """
    import sqlite3
    from app import create_app
    from config import TestingConfig

    legacy_db = tmp_path / "legacy_v1.sqlite"
    con = sqlite3.connect(str(legacy_db))
    con.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email VARCHAR(191) NOT NULL UNIQUE,
            password VARCHAR(255) NOT NULL,
            name VARCHAR(120) NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT 1,
            preferred_language VARCHAR(10) NOT NULL DEFAULT 'en',
            created_at DATETIME NOT NULL
        );
        CREATE TABLE prescriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            original_filename VARCHAR(255) NOT NULL,
            image_path VARCHAR(255) NOT NULL,
            file_type VARCHAR(50) NOT NULL,
            file_size INTEGER NOT NULL,
            status VARCHAR(30) NOT NULL DEFAULT 'completed',
            created_at DATETIME NOT NULL
        );
        CREATE TABLE medicines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prescription_id INTEGER NOT NULL,
            medicine_name VARCHAR(255) NOT NULL,
            dosage VARCHAR(100),
            frequency VARCHAR(100),
            created_at DATETIME NOT NULL
        );
        """
    )
    con.commit()
    con.close()

    class LegacyUpgradeConfig(TestingConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{legacy_db}"

    upgraded_app = create_app(LegacyUpgradeConfig)
    test_cli = upgraded_app.test_client()

    r_reg = test_cli.post(
        "/register",
        data={
            "full_name": "Legacy Upgraded User",
            "email": "legacy.upgrade@example.com",
            "password": "LegacyPass123!",
            "confirm_password": "LegacyPass123!",
        },
        follow_redirects=False,
    )
    assert r_reg.status_code == 302

    for route in ["/dashboard", "/reconciliation/", "/prescriptions/history", "/schedule/", "/medicines/", "/familycare", "/timeline", "/affordability", "/assistant/"]:
        r = test_cli.get(route)
        assert r.status_code == 200, f"Upgraded legacy route {route} returned {r.status_code}"
