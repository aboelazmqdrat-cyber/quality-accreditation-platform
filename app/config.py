"""إعدادات منصة جودة واعتماد."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
BACKUP_DIR = DATA_DIR / "backups"
FRONTEND_DIR = BASE_DIR / "frontend"

for _d in (DATA_DIR, UPLOAD_DIR, BACKUP_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    f"sqlite:///{(DATA_DIR / 'quality_platform.db').as_posix()}",
)

SECRET_FILE = DATA_DIR / ".app_secret"
if "APP_SECRET_KEY" in os.environ:
    SECRET_KEY = os.environ["APP_SECRET_KEY"]
elif SECRET_FILE.exists():
    SECRET_KEY = SECRET_FILE.read_text(encoding="utf-8").strip()
else:
    SECRET_KEY = secrets.token_hex(32)
    SECRET_FILE.write_text(SECRET_KEY, encoding="utf-8")

TOKEN_TTL_SECONDS = int(os.environ.get("TOKEN_TTL_SECONDS", 60 * 60 * 12))
MAX_UPLOAD_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", 20 * 1024 * 1024))  # 20 MB per file

# Optional external AI endpoint configuration (works locally without external keys too)
AI_PROVIDER_API_KEY = os.environ.get("AI_PROVIDER_API_KEY", "")
AI_PROVIDER_MODEL = os.environ.get("AI_PROVIDER_MODEL", "built-in-quality-expert-v1")
