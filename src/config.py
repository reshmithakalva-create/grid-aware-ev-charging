"""Application configuration."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
MODELS_DIR = ROOT / "models"
DB_PATH = DATA_DIR / "grid_ev.db"

DEFAULT_SITE_POWER_CAP_KW = 150.0

TARIFF_OFF_PEAK = 0.12
TARIFF_MID = 0.18
TARIFF_PEAK = 0.32

PRIORITY_WEIGHTS = {
    "critical": 5.0,
    "high": 3.0,
    "standard": 1.5,
    "low": 1.0,
}

# Simple ASCII statuses (hackathon-friendly)
STATUS_QUEUED = "Queued"
STATUS_CONNECTED = "Connected"
STATUS_CHARGING = "Charging"
STATUS_THROTTLED = "Throttled"
STATUS_COMPLETE = "Complete"

ACTIVE_STATUSES = (
    STATUS_QUEUED,
    STATUS_CONNECTED,
    STATUS_CHARGING,
    STATUS_THROTTLED,
)

CHARGING_STATUSES = (
    STATUS_CONNECTED,
    STATUS_CHARGING,
    STATUS_THROTTLED,
)

DATA_DIR.mkdir(parents=True, exist_ok=True)
MODELS_DIR.mkdir(parents=True, exist_ok=True)
