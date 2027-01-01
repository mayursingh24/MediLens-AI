import pytest
from app.utils.validators import validate_email, validate_password
from app.models.user import User


def test_validate_email():
    """Verify email validation rules."""
    assert validate_email("patient@example.com") is True
    assert validate_email("doctor.sharma@hospital.org") is True
    assert validate_email("invalid-email") is False
    assert validate_email("") is False
    assert validate_email(None) is False


def test_validate_password():
    """Verify strong password requirements."""
    # Valid passwords
    valid, err = validate_password("SecurePass123")
    assert valid is True
    assert err is None

    # Too short
    valid, err = validate_password("Short1")
    assert valid is False
    assert "8 characters" in err

    # Missing number
    valid, err = validate_password("PasswordWithoutNumber")
    assert valid is False
    assert "number" in err

    # Missing letters
    valid, err = validate_password("123456789")
    assert valid is False
    assert "letter" in err


def test_user_password_hashing():
    """Verify user model password hashing and verification."""
    user = User(email="test@medilens.ai", full_name="Test User")
    user.set_password("MySecretPass2026")

    assert user.password_hash != "MySecretPass2026"
    assert user.check_password("MySecretPass2026") is True
    assert user.check_password("WrongPassword") is False


def test_login_redirect_honors_safe_relative_next_url():
    """Protected route redirects back to relative next_url after login."""
    from app import create_app
    from app.extensions import db
    from app.models.profile import Profile
    from config import TestingConfig

    app = create_app(TestingConfig)
    with app.app_context():
        user = User(email="redirect@medilens.ai", full_name="Redirect User")
        user.set_password("SafePass123")
        db.session.add(user)
        db.session.flush()
        db.session.add(Profile(user_id=user.id, name="Redirect User", relationship="Me", is_default=True))
        db.session.commit()

    client = app.test_client()
    r1 = client.get("/schedule/")
    assert r1.status_code == 302
    assert "/login" in r1.headers["Location"]

    r2 = client.post("/login", data={"email": "redirect@medilens.ai", "password": "SafePass123"})
    assert r2.status_code == 302
    assert r2.headers["Location"].endswith("/schedule/")


def test_login_blocks_external_next_url_open_redirect():
    """Tampered protocol-relative or external next_url is ignored on login."""
    from app import create_app
    from app.extensions import db
    from app.models.profile import Profile
    from config import TestingConfig

    app = create_app(TestingConfig)
    with app.app_context():
        user = User(email="openredir@medilens.ai", full_name="Open Redir User")
        user.set_password("SafePass123")
        db.session.add(user)
        db.session.flush()
        db.session.add(Profile(user_id=user.id, name="Open Redir User", relationship="Me", is_default=True))
        db.session.commit()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["next_url"] = "//evil.example/phish"

    resp = client.post("/login", data={"email": "openredir@medilens.ai", "password": "SafePass123"})
    assert resp.status_code == 302
    assert "evil.example" not in resp.headers["Location"]
    assert resp.headers["Location"].endswith("/dashboard")


def test_login_error_does_not_leak_raw_exception(monkeypatch):
    """Unexpected database error during login shows generic message."""
    from app import create_app
    from app.routes import auth_routes
    from config import TestingConfig

    app = create_app(TestingConfig)

    class FailingQuery:
        def filter_by(self, **kwargs):
            raise RuntimeError("SECRET_DB_PASSWORD_LEAK")

    class FailingUser:
        query = FailingQuery()

    monkeypatch.setattr(auth_routes, "User", FailingUser)
    client = app.test_client()
    resp = client.post("/login", data={"email": "a@example.com", "password": "Password123"})
    assert resp.status_code == 400
    assert b"SECRET_DB_PASSWORD_LEAK" not in resp.data
    assert b"Login failed due to an unexpected error" in resp.data

