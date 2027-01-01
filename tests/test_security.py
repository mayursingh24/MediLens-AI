import pytest
import time
from datetime import date
from app.utils.file_handler import get_safe_file_path
from app.utils.security import (
    is_safe_redirect_url,
    _RATE_LIMITS,
    _RATE_LIMIT_EXPIRY,
    _prune_rate_limits,
)
from app import create_app
from app.extensions import db
from app.models.user import User
from app.models.profile import Profile
from app.models.prescription import Prescription
from app.models.medicine import Medicine
from app.models.schedule import Schedule
from app.models.medication_log import MedicationLog
from config import TestingConfig


def test_directory_traversal_prevention():
    """Verify get_safe_file_path blocks path traversal, null bytes, and sibling-prefix paths."""
    app = create_app(TestingConfig)
    with app.app_context():
        # Valid safe filename
        safe_path = get_safe_file_path("test_image.jpg")
        assert "uploads" in str(safe_path)

        # Directory traversal attempt
        with pytest.raises(PermissionError):
            get_safe_file_path("../../Windows/System32/cmd.exe")

        # Null byte injection attempt
        with pytest.raises(PermissionError):
            get_safe_file_path("test_image.jpg\x00.png")

        # Symlink pointing to sibling directory sharing the same string prefix
        base_dir = app.config["UPLOAD_FOLDER"].resolve()
        sibling_dir = base_dir.parent / f"{base_dir.name}_evil"
        sibling_dir.mkdir(exist_ok=True)
        sibling_file = sibling_dir / "secret.txt"
        sibling_file.write_text("secret")
        link_path = base_dir / "evil_link.txt"
        try:
            if link_path.exists() or link_path.is_symlink():
                link_path.unlink()
            link_path.symlink_to(sibling_file)
            with pytest.raises(PermissionError):
                get_safe_file_path("evil_link.txt")
        finally:
            if link_path.exists() or link_path.is_symlink():
                link_path.unlink()
            sibling_file.unlink(missing_ok=True)
            sibling_dir.rmdir()


def test_no_stack_traces_on_error(client=None):
    """Ensure error handlers return clean user-facing pages without raw stack traces."""
    app = create_app(TestingConfig)
    client = app.test_client()

    response = client.get("/non-existent-endpoint-404")
    assert response.status_code == 404
    assert b"Page Not Found" in response.data
    assert b"Traceback" not in response.data


@pytest.mark.parametrize("url,expected", [
    ("/dashboard", True),
    ("/schedule/?profile_id=2", True),
    ("/prescriptions/history", True),
    ("//evil.com/phish", False),
    ("/\\evil.com", False),
    ("https://evil.com/login", False),
    ("http://evil.com", False),
    ("javascript:alert(1)", False),
    ("/schedule\r\nSet-Cookie: evil=1", False),
    ("", False),
    (None, False),
])
def test_is_safe_redirect_url(url, expected):
    """Verify open-redirect guard only allows safe local relative paths."""
    assert is_safe_redirect_url(url) is expected


def test_rate_limit_prunes_expired_buckets():
    """Verify expired in-memory rate-limit entries are evicted."""
    _RATE_LIMITS.clear()
    _RATE_LIMIT_EXPIRY.clear()
    now = time.time()
    _RATE_LIMITS["login:1.2.3.4"] = [now - 120]
    _RATE_LIMIT_EXPIRY["login:1.2.3.4"] = now - 60
    _RATE_LIMITS["login:5.6.7.8"] = [now]
    _RATE_LIMIT_EXPIRY["login:5.6.7.8"] = now + 60

    _prune_rate_limits(now, force=True)

    assert "login:1.2.3.4" not in _RATE_LIMITS
    assert "login:1.2.3.4" not in _RATE_LIMIT_EXPIRY
    assert "login:5.6.7.8" in _RATE_LIMITS
    _RATE_LIMITS.clear()
    _RATE_LIMIT_EXPIRY.clear()


def test_schedule_log_blocks_cross_user_idor():
    """Ensure a user cannot log or overwrite another patient's medication schedule."""
    app = create_app(TestingConfig)
    with app.app_context():
        user_a = User(email="alice@medilens.ai", full_name="Alice Patient")
        user_a.set_password("AlicePass123")
        user_b = User(email="bob@medilens.ai", full_name="Bob Patient")
        user_b.set_password("BobPass1234")
        db.session.add_all([user_a, user_b])
        db.session.flush()

        prof_a = Profile(user_id=user_a.id, name="Alice", relationship="Me", is_default=True)
        prof_b = Profile(user_id=user_b.id, name="Bob", relationship="Me", is_default=True)
        db.session.add_all([prof_a, prof_b])
        db.session.flush()

        rx_a = Prescription(
            user_id=user_a.id,
            profile_id=prof_a.id,
            original_filename="rx_a.png",
            stored_filename="rx_a_stored.png",
            file_type="image",
            file_size=123,
            status="completed",
        )
        db.session.add(rx_a)
        db.session.flush()

        med_a = Medicine(
            prescription_id=rx_a.id,
            profile_id=prof_a.id,
            name="Metformin",
            strength="500 mg",
            is_user_verified=True,
        )
        db.session.add(med_a)
        db.session.flush()

        sched_a = Schedule(
            medicine_id=med_a.id,
            prescription_id=rx_a.id,
            profile_id=prof_a.id,
            user_id=user_a.id,
            time_slot="morning",
            reminder_time="08:00",
            dose_amount="1 tablet",
            start_date=date.today(),
            is_active=True,
        )
        db.session.add(sched_a)
        db.session.flush()

        orig_log = MedicationLog(
            schedule_id=sched_a.id,
            medicine_id=med_a.id,
            profile_id=prof_a.id,
            user_id=user_a.id,
            scheduled_date=date.today(),
            scheduled_time="08:00",
            action="taken",
            notes="Verified morning dose",
        )
        db.session.add(orig_log)
        db.session.commit()

        sched_a_id = sched_a.id
        user_b_id = user_b.id
        prof_b_id = prof_b.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = user_b_id
        sess["active_profile_id"] = prof_b_id

    resp = client.post("/schedule/log", json={"schedule_id": sched_a_id, "action": "skipped"})
    assert resp.status_code == 404

    with app.app_context():
        log_after = MedicationLog.query.filter_by(schedule_id=sched_a_id).first()
        assert log_after is not None
        assert log_after.action == "taken"
        assert log_after.notes == "Verified morning dose"

