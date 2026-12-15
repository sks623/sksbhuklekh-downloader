import os
import sys
from pathlib import Path

if os.environ.get("BHULEKH_ROOT"):
    ROOT_DIR = Path(os.environ["BHULEKH_ROOT"]).resolve()
elif getattr(sys, "frozen", False):
    ROOT_DIR = Path(sys.executable).resolve().parent
else:
    ROOT_DIR = Path(__file__).resolve().parents[2]
ASSET_ROOT = Path(getattr(sys, "_MEIPASS", ROOT_DIR)).resolve()
DATABASE_PATH = ROOT_DIR / "database" / "scraping_progress.db"
DATA_DIR = ROOT_DIR / "data"
OUTPUT_DIR = ROOT_DIR / "outputs"
LOG_DIR = ROOT_DIR / "logs"

BASE_URL = "https://bhulekh.ori.nic.in/"
ROR_URL = "https://bhulekh.ori.nic.in/RoRView.aspx"
KALAHANDI_DISTRICT_VALUE = "6"

DEFAULT_CHUNK_SIZE = 5
DEFAULT_WORKERS = 7
MAX_WORKERS = 15
DEFAULT_HEADLESS = True
DEFAULT_OUTPUT_MODE = "per_tahasil"

APP_HOST = "127.0.0.1"
APP_PORT = 8000
