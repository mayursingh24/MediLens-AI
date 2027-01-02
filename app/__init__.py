import os
import sys
import threading
from pathlib import Path
from flask import Flask, render_template, session, jsonify, request, send_from_directory
from config import Config
from app.extensions import db, migrate, cors
from app.utils.logger import setup_logger
from app.routes import register_blueprints
from app.models.user import User
from app.models.notification import Notification

_SCHEMA_SYNC_LOCK = threading.Lock()


def _bootstrap_database_state(flask_app: Flask) -> bool:
    """Ensure tables, legacy columns, and reference seed catalogs are ready without blocking boot."""
    with flask_app.app_context():
        try:
            import app.models  # noqa: F401
            db_uri = flask_app.config.get("SQLALCHEMY_DATABASE_URI", "")
            if db_uri == "sqlite:///:memory:":
                db.create_all()
                ready = True
            else:
                from app.utils.db_sync import sync_database_schema
                ready = bool(sync_database_schema())

            from app.services.drug_registry.abdm_service import seed_abdm_drug_reference
            from app.services.safety.recallguard_service import seed_cdsco_batch_alerts
            seed_abdm_drug_reference()
            seed_cdsco_batch_alerts()

            flask_app.extensions["schema_ready"] = ready
            flask_app.logger.info(f"Database schema initialized and synced (ready={ready}).")
            return ready
        except Exception as e:
            db.session.rollback()
            flask_app.extensions["schema_ready"] = False
            flask_app.logger.warning(f"Database initialization deferred: {e}")
            return False


def create_app(config_class=Config):
    """Application factory for MediLens AI 2.0."""
    flask_app = Flask(
        __name__,
        template_folder=str(Path(__file__).resolve().parent.parent / "templates"),
        static_folder=str(Path(__file__).resolve().parent.parent / "static")
    )
    flask_app.config.from_object(config_class)

    setup_logger(flask_app)

    for folder in [flask_app.config["UPLOAD_FOLDER"], flask_app.config["PROCESSED_FOLDER"], flask_app.config["LOG_DIR"]]:
        Path(folder).mkdir(parents=True, exist_ok=True)

    db.init_app(flask_app)
    migrate.init_app(flask_app, db)
    cors.init_app(flask_app)

    register_blueprints(flask_app)

    flask_app.extensions["schema_ready"] = False
    _bootstrap_database_state(flask_app)

    @flask_app.before_request
    def _ensure_schema_ready():
        if flask_app.extensions.get("schema_ready"):
            return
        if request.path.startswith("/static/") or request.path in (
            "/favicon.ico",
            "/robots.txt",
            "/sitemap.xml",
            "/llms.txt",
            "/site.webmanifest",
        ):
            return
        with _SCHEMA_SYNC_LOCK:
            if not flask_app.extensions.get("schema_ready"):
                _bootstrap_database_state(flask_app)

    @flask_app.route("/favicon.ico", methods=["GET"])
    def favicon():
        return send_from_directory(
            Path(flask_app.static_folder) / "images",
            "favicon.ico",
            mimetype="image/vnd.microsoft.icon",
        )

    @flask_app.route("/robots.txt", methods=["GET"])
    def robots_txt():
        return send_from_directory(
            flask_app.static_folder,
            "robots.txt",
            mimetype="text/plain; charset=utf-8",
        )

    @flask_app.route("/sitemap.xml", methods=["GET"])
    def sitemap_xml():
        return send_from_directory(
            flask_app.static_folder,
            "sitemap.xml",
            mimetype="application/xml; charset=utf-8",
        )

    @flask_app.route("/llms.txt", methods=["GET"])
    def llms_txt():
        return send_from_directory(
            flask_app.static_folder,
            "llms.txt",
            mimetype="text/plain; charset=utf-8",
        )

    @flask_app.route("/site.webmanifest", methods=["GET"])
    def web_manifest():
        return send_from_directory(
            flask_app.static_folder,
            "site.webmanifest",
            mimetype="application/manifest+json",
        )

    @flask_app.route("/health", methods=["GET"])
    def health_check():
        """Safe production health endpoint reporting DB connectivity & schema readiness (zero PII)."""
        from app.utils.db_sync import LAST_SYNC_REPORT, verify_schema_integrity
        db_uri = flask_app.config.get("SQLALCHEMY_DATABASE_URI", "")
        if not flask_app.extensions.get("schema_ready") and db_uri != "sqlite:///:memory:":
            with _SCHEMA_SYNC_LOCK:
                if not flask_app.extensions.get("schema_ready"):
                    _bootstrap_database_state(flask_app)

        try:
            missing = {} if db_uri == "sqlite:///:memory:" else verify_schema_integrity()
            status_ok = not missing
            return jsonify({
                "status": "ok" if status_ok else "degraded",
                "schema_ready": bool(flask_app.extensions.get("schema_ready")),
                "dialect": db.engine.dialect.name,
                "missing_schema": missing,
                "sync_errors": LAST_SYNC_REPORT.get("errors", [])[:10],
                "columns_added_count": len(LAST_SYNC_REPORT.get("columns_added", [])),
            }), 200 if status_ok else 503
        except Exception as exc:
            return jsonify({"status": "error", "schema_ready": False, "error": str(exc)[:200]}), 500

    @flask_app.cli.command("init-db")
    def init_db_command():
        """CLI helper to non-destructively initialize and sync database tables."""
        from app.utils.db_sync import sync_database_schema
        with flask_app.app_context():
            db.create_all()
            if not flask_app.config.get("SQLALCHEMY_DATABASE_URI", "").startswith("sqlite"):
                sync_database_schema()
            print("Database tables initialized successfully.")

    @flask_app.context_processor
    def inject_global_variables():
        current_user = None
        unread_notifications = 0
        if "user_id" in session:
            try:
                current_user = User.query.get(session["user_id"])
                unread_notifications = Notification.query.filter_by(
                    user_id=session["user_id"],
                    status="unread"
                ).count()
            except Exception:
                pass

        return {
            "current_user": current_user,
            "active_user_name": session.get("user_name"),
            "active_profile_id": session.get("active_profile_id"),
            "preferred_language": session.get("preferred_language", "en"),
            "unread_notifications_count": unread_notifications,
        }

    @flask_app.errorhandler(404)
    def page_not_found(e):
        if request.is_json or request.path.startswith("/api/"):
            return jsonify({"error": "Resource not found", "status": 404}), 404
        return render_template("base.html", error_title="Page Not Found", error_message="The requested page could not be located."), 404

    @flask_app.errorhandler(413)
    def file_too_large(e):
        msg = "File upload size exceeds the allowed limit (16 MB)."
        if request.is_json or request.path.startswith("/api/"):
            return jsonify({"error": msg, "status": 413}), 413
        return render_template("base.html", error_title="Upload Too Large", error_message=msg), 413

    @flask_app.errorhandler(500)
    def internal_error(e):
        flask_app.logger.error(f"Internal server error encountered: {e}")
        db.session.rollback()
        msg = "An unexpected error occurred. Our engineering team has logged this issue."
        if request.is_json or request.path.startswith("/api/"):
            return jsonify({"error": msg, "status": 500}), 500
        return render_template("base.html", error_title="Server Error", error_message=msg), 500

    return flask_app


if "pytest" not in sys.modules and os.environ.get("MEDILENS_NO_EAGER_APP") != "1":
    app = create_app()
