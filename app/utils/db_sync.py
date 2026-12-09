from typing import Any, Dict, List
from sqlalchemy import inspect, text
from app.extensions import db
from app.utils.logger import get_logger

logger = get_logger()

LAST_SYNC_REPORT: Dict[str, Any] = {
    "synced": False,
    "dialect": None,
    "tables_created": [],
    "columns_added": [],
    "errors": [],
}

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


def verify_schema_integrity() -> Dict[str, List[str]]:
    """Return missing tables/columns keyed by table name (empty dict means schema is complete)."""
    import app.models  # noqa: F401

    inspector = inspect(db.engine)
    existing_tables = {t.lower(): t for t in inspector.get_table_names()}
    missing: Dict[str, List[str]] = {}

    for tbl in db.Model.metadata.sorted_tables:
        actual_name = existing_tables.get(tbl.name.lower())
        if not actual_name:
            missing[tbl.name] = ["<TABLE_MISSING>"]
            continue
        existing_cols = {c["name"].lower() for c in inspector.get_columns(actual_name)}
        miss_cols = [col.name for col in tbl.columns if col.name.lower() not in existing_cols]
        if miss_cols:
            missing[tbl.name] = miss_cols
    return missing


def sync_database_schema() -> bool:
    """
    Non-destructively synchronize tables and missing columns on the active SQLAlchemy engine.
    Uses a single AUTOCOMMIT connection per call to prevent lock/transaction deadlocks.
    Returns True when all critical ORM tables and columns exist.
    """
    import app.models  # noqa: F401

    dialect_name = db.engine.dialect.name
    LAST_SYNC_REPORT.update({
        "synced": False,
        "dialect": dialect_name,
        "tables_created": [],
        "columns_added": [],
        "errors": [],
    })
    lock_acquired = False

    # Single AUTOCOMMIT connection avoids SQLAlchemy 2.0 autobegin locks blocking subsequent DDL
    with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if dialect_name == "mysql":
            try:
                res = conn.execute(text("SELECT GET_LOCK('medilens_schema_sync', 15)")).scalar()
                lock_acquired = bool(res)
            except Exception as exc:
                logger.debug(f"Schema sync advisory lock skipped: {exc}")

            # Disable strict zero-date blockers during ALTER TABLE on legacy rows
            try:
                conn.execute(text("SET SESSION sql_mode = ''"))
            except Exception as exc:
                LAST_SYNC_REPORT["errors"].append(f"sql_mode: {str(exc)[:180]}")

            # Ensure legacy core tables use InnoDB + DYNAMIC row format so all v2 columns and FKs fit
            for core_tbl in ("users", "profiles", "prescriptions", "medicines", "schedules", "medication_logs", "notifications", "audit_logs"):
                try:
                    conn.execute(text(f"ALTER TABLE `{core_tbl}` ENGINE=InnoDB ROW_FORMAT=DYNAMIC"))
                except Exception:
                    try:
                        conn.execute(text(f"ALTER TABLE `{core_tbl}` ENGINE=InnoDB"))
                    except Exception:
                        pass

        try:
            # 1. Create missing tables (batch first; per-table fallback if a legacy FK differs)
            before_tables = {t.lower() for t in inspect(conn).get_table_names()}
            try:
                db.metadata.create_all(bind=conn)
            except Exception as batch_exc:
                LAST_SYNC_REPORT["errors"].append(f"batch_create_all: {str(batch_exc)[:200]}")
                logger.warning(f"Batch create_all fallback to per-table creation: {batch_exc}")
                for tbl in db.metadata.sorted_tables:
                    if tbl.name.lower() not in before_tables:
                        try:
                            tbl.create(bind=conn, checkfirst=True)
                        except Exception as tbl_exc:
                            LAST_SYNC_REPORT["errors"].append(f"create {tbl.name}: {str(tbl_exc)[:200]}")
                            logger.warning(f"Could not create table '{tbl.name}': {tbl_exc}")

            after_tables = {t.lower(): t for t in inspect(conn).get_table_names()}
            for t_low, t_orig in after_tables.items():
                if t_low not in before_tables:
                    LAST_SYNC_REPORT["tables_created"].append(t_orig)

            # 2. Add any missing columns across every ORM table
            inspector = inspect(conn)
            for tbl in db.metadata.sorted_tables:
                actual_name = after_tables.get(tbl.name.lower())
                if not actual_name:
                    continue

                if dialect_name == "mysql":
                    try:
                        conn.execute(text(f"ALTER TABLE `{actual_name}` ROW_FORMAT=DYNAMIC"))
                    except Exception:
                        pass

                existing_cols = {c["name"].lower() for c in inspector.get_columns(actual_name)}
                for col in tbl.columns:
                    if col.name.lower() in existing_cols:
                        continue

                    try:
                        if dialect_name == "mysql" and col.name in _MYSQL_LARGE_TEXT_COLS:
                            col_type_sql = "MEDIUMTEXT"
                        else:
                            col_type_sql = col.type.compile(dialect=db.engine.dialect)

                        suffix = _safe_default_suffix(col, dialect_name=dialect_name)
                        stmt = f"ALTER TABLE `{actual_name}` ADD COLUMN `{col.name}` {col_type_sql} {suffix}"
                        conn.execute(text(stmt))
                        LAST_SYNC_REPORT["columns_added"].append(f"{actual_name}.{col.name}")
                        logger.info(f"Added missing column `{actual_name}`.`{col.name}` ({col_type_sql})")
                    except Exception as col_exc:
                        err_msg = str(col_exc).lower()
                        if "duplicate column" in err_msg or "already exists" in err_msg:
                            continue
                        LAST_SYNC_REPORT["errors"].append(f"{actual_name}.{col.name}: {str(col_exc)[:200]}")
                        logger.warning(f"Column sync failed for `{actual_name}`.`{col.name}`: {col_exc}")

            # 3. Copy legacy column aliases and ensure MediLens 2.0 optional fields stay nullable
            if dialect_name == "mysql":
                inspector = inspect(conn)
                if "prescriptions" in after_tables:
                    p_cols = {c["name"].lower() for c in inspector.get_columns(after_tables["prescriptions"])}
                    if "stored_filename" in p_cols and "image_path" in p_cols:
                        try:
                            conn.execute(text(
                                f"UPDATE `{after_tables['prescriptions']}` SET `image_path` = `stored_filename` "
                                "WHERE (`image_path` IS NULL OR `image_path` = '') AND `stored_filename` IS NOT NULL"
                            ))
                        except Exception:
                            pass

                if "medicines" in after_tables:
                    m_tbl = after_tables["medicines"]
                    m_cols = {c["name"].lower() for c in inspector.get_columns(m_tbl)}
                    if "name" in m_cols and "medicine_name" in m_cols:
                        try:
                            conn.execute(text(
                                f"UPDATE `{m_tbl}` SET `medicine_name` = `name` "
                                "WHERE (`medicine_name` IS NULL OR `medicine_name` = '') AND `name` IS NOT NULL"
                            ))
                        except Exception:
                            pass
                    for col_name, null_def in _NULLABLE_LEGACY_MEDICINE_COLS.items():
                        if col_name in m_cols:
                            try:
                                conn.execute(text(f"ALTER TABLE `{m_tbl}` MODIFY COLUMN `{col_name}` {null_def}"))
                            except Exception:
                                pass

            missing_after = verify_schema_integrity()
            if missing_after:
                LAST_SYNC_REPORT["errors"].append(f"remaining_missing: {missing_after}")
                logger.warning(f"Schema sync completed with missing items: {missing_after}")
                return False

            LAST_SYNC_REPORT["synced"] = True
            logger.info("Database schema synchronized successfully via SQLAlchemy engine.")
            return True
        finally:
            if lock_acquired:
                try:
                    conn.execute(text("SELECT RELEASE_LOCK('medilens_schema_sync')"))
                except Exception:
                    pass
