import os
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
MEDIA_DIR = DATA_DIR / "media"
OUT_DIR = DATA_DIR / "out"
TMP_DIR = DATA_DIR / "tmp"
SESSION_FILE = DATA_DIR / "account.session"
DB_PATH = DATA_DIR / "archive.db"

for _d in (DATA_DIR, MEDIA_DIR, OUT_DIR, TMP_DIR):
    _d.mkdir(parents=True, exist_ok=True)
try:
    SESSION_FILE.chmod(0o600)
except OSError:
    pass


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


BOT_TOKEN = os.environ["BOT_TOKEN"]
if "OWNER_ID" not in os.environ:
    raise RuntimeError("OWNER_ID is required")
OWNER_ID = _env_int("OWNER_ID", 0)
if "API_ID" not in os.environ:
    raise RuntimeError("API_ID is required")
API_ID = _env_int("API_ID", 0)
ALLOWED_IDS = {OWNER_ID} | {
    int(x.strip()) for x in os.getenv("ALLOWED_IDS", "").split(",") if x.strip().isdigit()
}
API_HASH = os.getenv("API_HASH", "")
PROXY_URL = os.getenv("PROXY_URL", "") or None     # e.g. socks5://127.0.0.1:9050
PUBLIC_URL = (os.getenv("PUBLIC_URL", "http://127.0.0.1:8092") or "http://127.0.0.1:8092").rstrip("/")
WEB_PORT = _env_int("PORT", 8092)
WEB_HOST = os.getenv("BIND_HOST", "127.0.0.1")
BACKFILL_MAX_PER_CHAT = _env_int("BACKFILL_MAX_PER_CHAT", 15000)
