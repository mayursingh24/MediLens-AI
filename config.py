import os
import urllib.parse
from pathlib import Path
from dotenv import load_dotenv

# Base directory
BASE_DIR = Path(__file__).resolve().parent

# Load .env file
load_dotenv(BASE_DIR / ".env", override=True)


class Config:
    """Base application configuration."""

    SECRET_KEY = os.getenv("SECRET_KEY", "medilens-ai-default-insecure-secret-key-change-me")
    TEMPLATES_AUTO_RELOAD = True

    # MySQL Configuration: Auto-detects Railway, Docker, and standard env variables
    raw_db_url = os.getenv("DATABASE_URL") or os.getenv("MYSQL_URL") or os.getenv("MYSQL_PUBLIC_URL")
    if raw_db_url and not raw_db_url.startswith("${{"):
        if raw_db_url.startswith("mysql://"):
            raw_db_url = raw_db_url.replace("mysql://", "mysql+pymysql://", 1)
        SQLALCHEMY_DATABASE_URI = raw_db_url
    else:
        MYSQL_HOST = os.getenv("MYSQLHOST") or os.getenv("MYSQL_HOST", "localhost")
        MYSQL_PORT = int(os.getenv("MYSQLPORT") or os.getenv("MYSQL_PORT", 3306))
        MYSQL_USER = os.getenv("MYSQLUSER") or os.getenv("MYSQL_USER", "root")
        MYSQL_PASSWORD = os.getenv("MYSQLPASSWORD") or os.getenv("MYSQL_PASSWORD", "")
        MYSQL_DATABASE = os.getenv("MYSQLDATABASE") or os.getenv("MYSQL_DATABASE", "railway")

        _password_encoded = urllib.parse.quote_plus(MYSQL_PASSWORD)
        SQLALCHEMY_DATABASE_URI = (
            f"mysql+pymysql://{MYSQL_USER}:{_password_encoded}@{MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DATABASE}?charset=utf8mb4"
        )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_recycle": 280,
        "pool_pre_ping": True,
        "connect_args": {"connect_timeout": 15},
    }

    # Uploads
    UPLOAD_FOLDER = BASE_DIR / "uploads" / "prescriptions"
    PROCESSED_FOLDER = BASE_DIR / "uploads" / "processed"
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB max upload size
    ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "pdf"}

    # External APIs & Indian Health Registries
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    MAPS_API_KEY = os.getenv("MAPS_API_KEY", "")
    ABDM_DRUG_REGISTRY_URL = os.getenv("ABDM_DRUG_REGISTRY_URL", "https://drugregistrysbx.abdm.gov.in/dr/v3")
    ABDM_CLIENT_ID = os.getenv("ABDM_CLIENT_ID", "")
    ABDM_CLIENT_SECRET = os.getenv("ABDM_CLIENT_SECRET", "")

    # Tesseract and Poppler configuration
    _is_windows = os.name == "nt"
    TESSERACT_CMD = os.getenv("TESSERACT_CMD", r"C:\Program Files\Tesseract-OCR\tesseract.exe" if _is_windows else "tesseract")
    POPPLER_PATH = os.getenv("POPPLER_PATH", r"C:\poppler\poppler-26.02.0\Library\bin" if _is_windows else "")

    # Logging
    LOG_DIR = BASE_DIR / "logs"
    LOG_FILE = LOG_DIR / "app.log"


class TestingConfig(Config):
    """Testing configuration — defaults to isolated in-memory SQLite unless TEST_DATABASE_URL is provided."""

    TESTING = True
    WTF_CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:")
    SQLALCHEMY_ENGINE_OPTIONS = {}
