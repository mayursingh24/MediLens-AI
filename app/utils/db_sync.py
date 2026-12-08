import os
import urllib.parse
from sqlalchemy import inspect, text
from flask import current_app
from app.extensions import db
from app.utils.logger import get_logger

logger = get_logger()

_MYSQL_LARGE_TEXT_COLS = {
    "raw_ocr_text",
    "gemini_raw_response",
    "raw_vlm_output",
    "parsed_payload_json",
    "comparison_data_json",
    "clinical_safety_json",
    "external_intelligence_json",
    "dietary_guidelines_json",
    "summary_json",
    "safety_summary_json",
}

_NULLABLE_LEGACY_MEDICINE_COLS = {
    "duration": "VARCHAR(100) NULL",
    "strength": "VARCHAR(100) NULL",
    "form": "VARCHAR(100) NULL",
    "dosage": "VARCHAR(100) NULL",
    "frequency": "VARCHAR(100) NULL",
    "morning": "FLOAT NULL",
    "afternoon": "FLOAT NULL",
    "evening": "FLOAT NULL",
    "night": "FLOAT NULL",
    "duration_days": "INT NULL",
    "quantity": "INT NULL",
}


def _safe_default_suffix(col, dialect_name: str = "mysql") -> str:
    """Return a safe ADD COLUMN nullability/default clause for existing legacy rows."""
    default = col.default
    col_type_str = str(col.type).upper()

    if "TEXT" in col_type_str or "BLOB" in col_type_str or col.nullable:
        return "NULL"

    if default is not None and not callable(default.arg):
        val = default.arg
        if isinstance(val, bool):
            return f"NOT NULL DEFAULT {1 if val else 0}"
        if isinstance(val, (int, float)):
            return f"NOT NULL DEFAULT {val}"
        if isinstance(val, str):
            escaped = val.replace("'", "''")
            return f"NOT NULL DEFAULT '{escaped}'"

    if "BOOLEAN" in col_type_str or "TINYINT" in col_type_str:
        return "NOT NULL DEFAULT 0"
    if "INT" in col_type_str:
        return "NULL"
    if "DATETIME" in col_type_str or "TIMESTAMP" in col_type_str:
        if dialect_name == "sqlite":
            return "NULL"
        return "NOT NULL DEFAULT CURRENT_TIMESTAMP"
    return "NULL"


def _sync_with_sqlalchemy_engine() -> None:
    """Create missing tables and add any missing ORM columns non-destructively via db.engine."""
    import app.models  # noqa: F401

    dialect_name = db.engine.dialect.name
    lock_acquired = False

    with db.engine.connect() as conn:
        if dialect_name == "mysql":
            try:
                res = conn.execute(text("SELECT GET_LOCK('medilens_schema_sync', 15)")).scalar()
                lock_acquired = bool(res)
            except Exception as exc:
                logger.debug(f"Schema sync advisory lock skipped: {exc}")

            # Ensure legacy core tables use InnoDB so new v2 FK constraints can reference them
            for core_tbl in ("users", "profiles", "prescriptions", "medicines", "schedules", "medication_logs", "notifications", "audit_logs"):
                try:
                    with db.engine.begin() as eng_conn:
                        eng_conn.execute(text(f"ALTER TABLE `{core_tbl}` ENGINE=InnoDB"))
                except Exception:
                    pass

        try:
            # 1. Create missing tables (batch first; fall back per-table if any legacy FK differs)
            try:
                db.metadata.create_all(bind=db.engine)
            except Exception as batch_exc:
                logger.warning(f"Batch create_all fallback to per-table creation: {batch_exc}")
                inspector = inspect(db.engine)
                existing = set(inspector.get_table_names())
                for tbl in db.metadata.sorted_tables:
                    if tbl.name not in existing:
                        try:
                            tbl.create(bind=db.engine, checkfirst=True)
                        except Exception as tbl_exc:
                            logger.warning(f"Could not create table '{tbl.name}': {tbl_exc}")

            # 2. Sync missing columns across all registered ORM tables
            inspector = inspect(db.engine)
            existing_tables = set(inspector.get_table_names())

            for tbl in db.metadata.sorted_tables:
                if tbl.name not in existing_tables:
                    continue

                existing_cols = {c["name"] for c in inspector.get_columns(tbl.name)}
                for col in tbl.columns:
                    if col.name in existing_cols:
                        continue

                    try:
                        if dialect_name == "mysql" and col.name in _MYSQL_LARGE_TEXT_COLS:
                            col_type_sql = "MEDIUMTEXT"
                        else:
                            col_type_sql = col.type.compile(dialect=db.engine.dialect)

                        if dialect_name == "mysql" and col_type_sql.upper() == "DATETIME":
                            col_type_sql = "DATETIME"
                        if dialect_name == "mysql" and col.name == "generic_name" and col_type_sql.upper() == "TEXT":
                            col_type_sql = "TEXT"

                        suffix = _safe_default_suffix(col, dialect_name=dialect_name)
                        stmt = f"ALTER TABLE `{tbl.name}` ADD COLUMN `{col.name}` {col_type_sql} {suffix}"
                        with db.engine.begin() as ddl_conn:
                            ddl_conn.execute(text(stmt))
                        logger.info(f"Added missing column `{tbl.name}`.`{col.name}` ({col_type_sql})")
                    except Exception as col_exc:
                        err_msg = str(col_exc).lower()
                        if "duplicate column" in err_msg or "already exists" in err_msg:
                            continue
                        logger.warning(f"Column sync notice for `{tbl.name}`.`{col.name}`: {col_exc}")

            # 3. Copy legacy column aliases and ensure MediLens 2.0 optional fields stay nullable
            if dialect_name == "mysql":
                inspector = inspect(db.engine)
                if "prescriptions" in existing_tables:
                    p_cols = {c["name"] for c in inspector.get_columns("prescriptions")}
                    if "stored_filename" in p_cols and "image_path" in p_cols:
                        try:
                            with db.engine.begin() as ddl_conn:
                                ddl_conn.execute(text(
                                    "UPDATE `prescriptions` SET `image_path` = `stored_filename` "
                                    "WHERE (`image_path` IS NULL OR `image_path` = '') AND `stored_filename` IS NOT NULL"
                                ))
                        except Exception:
                            pass

                if "medicines" in existing_tables:
                    m_cols = {c["name"] for c in inspector.get_columns("medicines")}
                    if "name" in m_cols and "medicine_name" in m_cols:
                        try:
                            with db.engine.begin() as ddl_conn:
                                ddl_conn.execute(text(
                                    "UPDATE `medicines` SET `medicine_name` = `name` "
                                    "WHERE (`medicine_name` IS NULL OR `medicine_name` = '') AND `name` IS NOT NULL"
                                ))
                        except Exception:
                            pass
                    for col_name, null_def in _NULLABLE_LEGACY_MEDICINE_COLS.items():
                        if col_name in m_cols:
                            try:
                                with db.engine.begin() as ddl_conn:
                                    ddl_conn.execute(text(f"ALTER TABLE `medicines` MODIFY COLUMN `{col_name}` {null_def}"))
                            except Exception:
                                pass

            logger.info("Database schema synchronized successfully via SQLAlchemy engine.")
        finally:
            if lock_acquired:
                try:
                    conn.execute(text("SELECT RELEASE_LOCK('medilens_schema_sync')"))
                except Exception:
                    pass


def sync_database_schema():
    """
    Non-destructively synchronize tables and missing columns using the active
    Flask-SQLAlchemy engine across MySQL and file-backed SQLite databases.
    """
    _sync_with_sqlalchemy_engine()
