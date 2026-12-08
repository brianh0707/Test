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
