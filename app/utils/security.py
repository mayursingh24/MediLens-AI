import time
from functools import wraps
from urllib.parse import urlsplit
from flask import session, redirect, url_for, request, jsonify, flash
from app.models.audit_log import AuditLog
from app.extensions import db


# In-memory sliding window rate limiter for critical endpoints (AI & Auth)
_RATE_LIMITS = {}
_RATE_LIMIT_EXPIRY = {}
_RATE_LIMIT_MAX_KEYS = 2048
_last_rate_limit_prune = 0.0


def _prune_rate_limits(current_time: float, force: bool = False) -> None:
    """Evict expired IP rate-limit buckets to prevent unbounded memory growth."""
    global _last_rate_limit_prune
    if not force and len(_RATE_LIMITS) < _RATE_LIMIT_MAX_KEYS and (current_time - _last_rate_limit_prune) < 60.0:
        return
    expired_keys = [k for k, expires_at in _RATE_LIMIT_EXPIRY.items() if expires_at <= current_time]
    for k in expired_keys:
        _RATE_LIMITS.pop(k, None)
        _RATE_LIMIT_EXPIRY.pop(k, None)
    _last_rate_limit_prune = current_time


def is_safe_redirect_url(target: str) -> bool:
    """Allow only local relative redirect paths (blocks open redirects and scheme injection)."""
    if not target or not isinstance(target, str):
        return False
    if "\\" in target or any(ch in target for ch in ("\r", "\n", "\t", "\x00")):
        return False
    parsed = urlsplit(target)
    return (
        not parsed.scheme
        and not parsed.netloc
        and parsed.path.startswith("/")
        and not parsed.path.startswith("//")
    )


def rate_limit(limit_count: int = 15, per_seconds: int = 60):
    """Rate limiter decorator for sensitive routes (e.g. AI analysis, login)."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "127.0.0.1").split(",")[0].strip()
            key = f"{f.__name__}:{client_ip}"
            current_time = time.time()

            _prune_rate_limits(current_time)

            window_start = current_time - per_seconds
            timestamps = [t for t in _RATE_LIMITS.get(key, []) if t > window_start]

            if len(timestamps) >= limit_count:
                retry_after = int(per_seconds - (current_time - timestamps[0]))
                if request.is_json or request.path.startswith("/api/"):
                    return jsonify({
                        "error": "Too many requests. Please slow down.",
                        "retry_after_seconds": max(1, retry_after)
                    }), 429
                flash(f"Too many requests. Please wait {max(1, retry_after)} seconds.", "danger")
                return redirect(request.referrer or url_for("dashboard.index"))

            timestamps.append(current_time)
            _RATE_LIMITS[key] = timestamps
            _RATE_LIMIT_EXPIRY[key] = current_time + per_seconds

            return f(*args, **kwargs)
        return wrapped
    return decorator


def login_required(f):
    """Decorator to require login for web and API routes."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required", "status": "unauthorized"}), 401
            next_target = request.full_path.rstrip("?") if request.query_string else request.path
            if is_safe_redirect_url(next_target):
                session["next_url"] = next_target
            flash("Please log in to access this page.", "warning")
            return redirect(url_for("auth.login"))
        return f(*args, **kwargs)
    return decorated_function


def record_audit(action: str, resource_type: str, resource_id: int = None, details: dict = None):
    """Safely log security-relevant actions to the audit_logs table."""
    try:
        user_id = session.get("user_id")
        client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
        log = AuditLog(
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            ip_address=client_ip[:45],
        )
        log.details = details or {}
        db.session.add(log)
        db.session.commit()
    except Exception:
        db.session.rollback()
