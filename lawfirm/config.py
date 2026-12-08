"""Firm-wide settings. Override with environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MATTERS_DIR = Path(os.environ.get("LAWFIRM_MATTERS_DIR", ROOT / "matters"))
CLIENTS_DB = Path(os.environ.get("LAWFIRM_CLIENTS_DB", ROOT / "data" / "clients.json"))

MODEL = os.environ.get("LAWFIRM_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("LAWFIRM_EFFORT")  # optional override for every agent: low | medium | high | xhigh | max
MAX_TOKENS = 16000
MAX_AGENT_TURNS = 25  # safety stop for any one agent loop

DRAFT_BANNER = (
    "DRAFT - PRIVILEGED & CONFIDENTIAL - ATTORNEY WORK PRODUCT\n"
    "Prepared with AI assistance. Must be reviewed and approved by a licensed attorney "
    "before use. Verify every citation and deadline independently.\n"
)

# ---------- desktop app: data lives in the user's Documents folder ----------

DESKTOP_HOME = Path.home() / "Documents" / "AI Law Firm"
SETTINGS_FILE: Path | None = None
API_KEY: str | None = None  # set from the desktop Settings screen; else SDK default credentials


def use_home(home: Path) -> None:
    """Point the firm at a data folder (matters, conflicts list, settings) and load settings."""
    global MATTERS_DIR, CLIENTS_DB, SETTINGS_FILE
    home.mkdir(parents=True, exist_ok=True)
    MATTERS_DIR = home / "matters"
    CLIENTS_DB = home / "clients.json"
    SETTINGS_FILE = home / "settings.json"
    if not CLIENTS_DB.exists():
        sample = ROOT / "data" / "clients.json"
        CLIENTS_DB.write_text(sample.read_text() if sample.exists() else '{"parties": []}')
    load_settings()


def load_settings() -> dict:
    global MODEL, API_KEY
    import json

    data = json.loads(SETTINGS_FILE.read_text()) if SETTINGS_FILE and SETTINGS_FILE.exists() else {}
    MODEL = data.get("model") or MODEL
    API_KEY = data.get("api_key") or API_KEY
    return data


def save_settings(**changes) -> None:
    import json

    data = load_settings()
    data.update({k: v for k, v in changes.items() if v is not None})
    SETTINGS_FILE.write_text(json.dumps(data, indent=2))
    try:
        SETTINGS_FILE.chmod(0o600)  # API key: readable by this user only
    except OSError:
        pass
    load_settings()
