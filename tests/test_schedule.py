import pytest
from datetime import date
from app.models.medicine import Medicine
from app.services.medication.schedule_service import generate_schedules_for_medicine


def test_schedule_generation_slots():
    """Verify schedule creation converts 1-0-1 pattern to morning and night slots."""
    med = Medicine(
        id=1,
        prescription_id=1,
        profile_id=1,
        name="Paracetamol",
        strength="500 mg",
        form="Tablet",
        frequency="1-0-1",
        morning=1.0,
        afternoon=0.0,
        evening=0.0,
        night=1.0,
        duration_days=5,
        food_instruction="After food",
    )

    schedules = generate_schedules_for_medicine(med, user_id=1, start_date=date(2026, 10, 1))
    assert len(schedules) == 2

    morning_sched = next((s for s in schedules if s.time_slot == "morning"), None)
    assert morning_sched is not None
    assert morning_sched.reminder_time == "08:00"
    assert morning_sched.dose_amount == "1 Tablet"
    assert morning_sched.food_instruction == "After food"

    night_sched = next((s for s in schedules if s.time_slot == "night"), None)
    assert night_sched is not None
    assert night_sched.reminder_time == "21:00"
    assert night_sched.dose_amount == "1 Tablet"


def test_schedule_respects_custom_times():
    """Verify user can personalize reminder times without altering frequency."""
    med = Medicine(
        id=2,
        prescription_id=1,
        profile_id=1,
        name="Metformin",
        morning=1.0,
        afternoon=0.0,
        evening=0.0,
        night=0.0,
    )

    custom_times = {"morning": "07:30"}
    schedules = generate_schedules_for_medicine(med, user_id=1, custom_times=custom_times)
    assert len(schedules) == 1
    assert schedules[0].reminder_time == "07:30"


def test_adherence_service_logs_clears_notes_and_validates():
    """Verify adherence recording, note clearing, metrics math, and input validation."""
    from app import create_app
    from app.extensions import db
    from app.models.user import User
    from app.models.profile import Profile
    from app.models.prescription import Prescription
    from app.models.schedule import Schedule
    from app.services.medication.adherence_service import (
        record_medication_action,
        calculate_adherence_metrics,
    )
    from config import TestingConfig

    app = create_app(TestingConfig)
    with app.app_context():
        user = User(email="adh@medilens.ai", full_name="Adh User")
        user.set_password("StrongPass123")
        other = User(email="other@medilens.ai", full_name="Other User")
        other.set_password("StrongPass123")
        db.session.add_all([user, other])
        db.session.flush()

        prof = Profile(user_id=user.id, name="Adh User", relationship="Me", is_default=True)
        db.session.add(prof)
        db.session.flush()

        rx = Prescription(
            user_id=user.id,
            profile_id=prof.id,
            original_filename="rx.png",
            stored_filename="rx_store.png",
            file_type="image",
            file_size=100,
            status="completed",
        )
        db.session.add(rx)
        db.session.flush()

        med = Medicine(prescription_id=rx.id, profile_id=prof.id, name="Vitamin D", is_user_verified=True)
        db.session.add(med)
        db.session.flush()

        sched = Schedule(
            medicine_id=med.id,
            prescription_id=rx.id,
            profile_id=prof.id,
            user_id=user.id,
            time_slot="morning",
            reminder_time="08:00",
            dose_amount="1 tablet",
            start_date=date.today(),
            is_active=True,
        )
        db.session.add(sched)
        db.session.commit()

        entry = record_medication_action(sched.id, user.id, "TAKEN", notes="With breakfast")
        assert entry.action == "taken"
        assert entry.notes == "With breakfast"

        # Passing empty string should explicitly clear notes
        updated = record_medication_action(sched.id, user.id, "skipped", notes="")
        assert updated.action == "skipped"
        assert updated.notes == ""

        # Another user cannot mutate this schedule
        with pytest.raises(ValueError, match="Schedule not found"):
            record_medication_action(sched.id, other.id, "taken")

        # Invalid action is rejected
        with pytest.raises(ValueError, match="Invalid adherence action"):
            record_medication_action(sched.id, user.id, "deleted")

        # Invalid period is rejected
        with pytest.raises(ValueError, match="positive integer"):
            calculate_adherence_metrics(user.id, days=0)

        # Correct metrics calculation for today's single expected dose
        metrics = calculate_adherence_metrics(user.id, profile_id=prof.id, days=7)
        assert metrics["total_expected"] == 1
        assert metrics["taken"] == 0
        assert metrics["skipped"] == 1
        assert metrics["adherence_percentage"] == 0.0


def test_schedule_routes_validate_schedule_id_and_reminder_time():
    """Verify /schedule/log rejects bad IDs with 400 and edit-time rejects invalid HH:MM."""
    from app import create_app
    from app.extensions import db
    from app.models.user import User
    from app.models.profile import Profile
    from app.models.prescription import Prescription
    from app.models.schedule import Schedule
    from config import TestingConfig

    app = create_app(TestingConfig)
    with app.app_context():
        user = User(email="sched@medilens.ai", full_name="Sched User")
        user.set_password("StrongPass123")
        db.session.add(user)
        db.session.flush()

        prof = Profile(user_id=user.id, name="Sched User", relationship="Me", is_default=True)
        db.session.add(prof)
        db.session.flush()

        rx = Prescription(
            user_id=user.id,
            profile_id=prof.id,
            original_filename="rx.png",
            stored_filename="rx_s2.png",
            file_type="image",
            file_size=100,
            status="completed",
        )
        db.session.add(rx)
        db.session.flush()

        med = Medicine(prescription_id=rx.id, profile_id=prof.id, name="Aspirin", is_user_verified=True)
        db.session.add(med)
        db.session.flush()

        sched = Schedule(
            medicine_id=med.id,
            prescription_id=rx.id,
            profile_id=prof.id,
            user_id=user.id,
            time_slot="morning",
            reminder_time="08:00",
            dose_amount="1 tablet",
            start_date=date.today(),
            is_active=True,
        )
        db.session.add(sched)
        db.session.commit()
        user_id, prof_id, sched_id = user.id, prof.id, sched.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["active_profile_id"] = prof_id

    # Non-numeric schedule_id returns 400 (not 500)
    bad_resp = client.post("/schedule/log", json={"schedule_id": "abc", "action": "taken"})
    assert bad_resp.status_code == 400

    # Invalid HH:MM values are rejected and do not overwrite reminder_time
    for bad_time in ("99:99", "24:00", "ab:cd", "8:00"):
        client.post(f"/schedule/{sched_id}/edit-time", data={"reminder_time": bad_time})
        with app.app_context():
            assert db.session.get(Schedule, sched_id).reminder_time == "08:00"

    # Valid HH:MM updates reminder_time
    client.post(f"/schedule/{sched_id}/edit-time", data={"reminder_time": "23:45"})
    with app.app_context():
        assert db.session.get(Schedule, sched_id).reminder_time == "23:45"


def test_schedule_qid_four_slots_not_truncated():
    """Regression: 1-1-1-1 (QID) must create all four daily slots including evening."""
    med = Medicine(
        id=3,
        prescription_id=1,
        profile_id=1,
        name="Amoxicillin",
        strength="500 mg",
        form="Capsule",
        dosage="1 capsule",
        frequency="1-1-1-1",
    )
    schedules = generate_schedules_for_medicine(med, user_id=1, start_date=date(2027, 1, 1))
    assert [s.time_slot for s in schedules] == ["morning", "afternoon", "evening", "night"]


def test_schedule_blocks_substring_and_prn_false_positives():
    """Ordinary prose ('after food', 'for 3 months') and PRN/SOS text must not invent reminders."""
    for freq in ("after food", "for 3 months", "1-0-1 SOS", "BD PRN", "twice weekly"):
        med = Medicine(
            id=4,
            prescription_id=1,
            profile_id=1,
            name="Paracetamol",
            form="Tablet",
            frequency=freq,
        )
        assert generate_schedules_for_medicine(med, user_id=1) == []


def test_schedule_supports_1_0_0_1_and_fractional_without_dosage():
    """1-0-0-1 keeps morning+night and 0.5-0-0.5 preserves fractional doses."""
    med_mn = Medicine(
        id=5,
        prescription_id=1,
        profile_id=1,
        name="Insulin Mix",
        form="Unit",
        dosage="1 dose",
        frequency="1-0-0-1",
    )
    assert [s.time_slot for s in generate_schedules_for_medicine(med_mn, user_id=1)] == ["morning", "night"]

    med_half = Medicine(
        id=6,
        prescription_id=1,
        profile_id=1,
        name="Levothyroxine",
        form="Tablet",
        frequency="0.5-0-0.5",
    )
    scheds = generate_schedules_for_medicine(med_half, user_id=1)
    assert [(s.time_slot, s.dose_amount) for s in scheds] == [
        ("morning", "0.5 Tablet"),
        ("night", "0.5 Tablet"),
    ]


def test_display_frequency_preserves_evening_and_fraction():
    """Medicine.display_frequency must not drop evening or truncate 0.5 to 0."""
    evening_med = Medicine(
        id=7,
        prescription_id=1,
        profile_id=1,
        name="Montelukast",
        evening=1.0,
    )
    assert evening_med.display_frequency == "0-0-1-0"

    half_med = Medicine(
        id=8,
        prescription_id=1,
        profile_id=1,
        name="Warfarin",
        morning=0.5,
        night=0.5,
    )
    assert half_med.display_frequency == "0.5-0-0.5"

