"""Configuration loaded from the .env file / environment variables."""
from __future__ import annotations

import os
import re
import secrets
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

USERNAME_RE = re.compile(r"[A-Za-z0-9_.@-]{1,64}")


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        return int(value)
    except ValueError:
        raise SystemExit(f"Config error: {name} must be an integer, got {value!r}")


def env_path(name: str, default: str) -> Path:
    path = Path(os.getenv(name) or default)
    return (path if path.is_absolute() else BASE_DIR / path).resolve()


def parse_users(raw: str | None, role: str) -> dict[str, dict[str, str]]:
    """Parse "user1:pass1,user2:pass2" (commas or newlines separate entries)."""
    users = {}
    for entry in re.split(r"[,\n]", raw or ""):
        entry = entry.strip()
        if not entry:
            continue
        name, sep, password = entry.partition(":")
        name = name.strip()
        if not sep or not password:
            raise SystemExit(f"Config error: invalid user entry for {name!r} (expected username:password)")
        if not USERNAME_RE.fullmatch(name):
            raise SystemExit(f"Config error: invalid username {name!r} (allowed: letters, digits, _ . @ -)")
        users[name] = {"password": password, "role": role}
    return users


APP_TITLE = os.getenv("APP_TITLE", "File Browser")

USERS = parse_users(os.getenv("USERS"), "user")
USERS.update(parse_users(os.getenv("ADMIN_USERS"), "admin"))  # admin wins on duplicate names
if not USERS and "hash-password" not in sys.argv:
    raise SystemExit("Config error: no users configured. Set ADMIN_USERS and/or USERS in .env")

SECRET_KEY = os.getenv("SECRET_KEY", "")
if len(SECRET_KEY) < 16:
    SECRET_KEY = secrets.token_hex(32)
    print("WARNING: SECRET_KEY missing/too short in .env - using a random one. "
          "Sessions and share links will be invalidated on every restart.", file=sys.stderr)

STORAGE_DIR = env_path("STORAGE_DIR", "storage")
TMP_DIR = env_path("TMP_DIR", ".tmp")
LOG_DIR = env_path("LOG_DIR", "logs")
if TMP_DIR == STORAGE_DIR or STORAGE_DIR in TMP_DIR.parents:
    raise SystemExit("Config error: TMP_DIR must not be inside STORAGE_DIR")

MAX_UPLOAD_BYTES = env_int("MAX_UPLOAD_MB", 10240) * 1024 * 1024  # 0 = unlimited
CHUNK_BYTES = max(1, env_int("UPLOAD_CHUNK_MB", 8)) * 1024 * 1024
PRIVATE_USER_FOLDERS = env_bool("PRIVATE_USER_FOLDERS", False)
USERS_CAN_MODIFY = env_bool("USERS_CAN_MODIFY", False)
SHARE_LINKS_ENABLED = env_bool("SHARE_LINKS_ENABLED", True)
SESSION_HOURS = env_int("SESSION_HOURS", 12)
LOGIN_MAX_ATTEMPTS = env_int("LOGIN_MAX_ATTEMPTS", 5)
LOGIN_LOCKOUT_MINUTES = env_int("LOGIN_LOCKOUT_MINUTES", 15)
BEHIND_PROXY = env_bool("BEHIND_PROXY", True)
SECURE_COOKIES = env_bool("SECURE_COOKIES", False)
HOST = os.getenv("HOST", "127.0.0.1")
PORT = env_int("PORT", 5000)
THREADS = env_int("THREADS", 16)

for _d in (STORAGE_DIR, TMP_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)
