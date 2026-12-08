"""Login secret for the Majsoul WebSocket API (current format).

The secret is a JSON object kept ONLY in secrets/majsoul.json (mode 600,
gitignored). It is never printed, logged, or committed.

Format (user-specified 2026-12-09):
  {
    "uid":       "<Data.UserInfo.ID の値>",
    "token":     "<Data.UserInfo.Token の値>",
    "device_id": "<DeviceID の値>",
    "gateway":   "wss://jpgsbk.mahjongsoul.com/gateway"
  }
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET_PATH = ROOT / "secrets" / "majsoul.json"
DEFAULT_GATEWAY = "wss://jpgsbk.mahjongsoul.com/gateway"
REQUIRED = ("uid", "token", "device_id")


class SecretMissing(Exception):
    pass


class SecretInvalid(Exception):
    pass


def load_login_secret():
    """Return the login secret dict. Raises SecretMissing / SecretInvalid.
    Callers must never log or print the returned values."""
    if not SECRET_PATH.exists():
        raise SecretMissing("secrets/majsoul.json not set")
    try:
        data = json.loads(SECRET_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        raise SecretInvalid(f"secrets/majsoul.json is not valid JSON ({type(e).__name__})")
    if not isinstance(data, dict):
        raise SecretInvalid("secrets/majsoul.json must be a JSON object")
    missing = [k for k in REQUIRED if not data.get(k)]
    if missing:
        raise SecretInvalid("missing fields: " + ", ".join(missing))
    data.setdefault("gateway", DEFAULT_GATEWAY)
    return data


def secret_status():
    """Presence/validity only — never includes any secret value."""
    try:
        load_login_secret()
        return {"present": True, "valid": True}
    except SecretMissing:
        return {"present": False, "valid": False}
    except SecretInvalid as e:
        return {"present": True, "valid": False, "reason": str(e)}
