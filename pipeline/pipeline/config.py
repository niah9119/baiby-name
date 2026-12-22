"""Configuration for the import pipeline."""

import os
from pathlib import Path


# Base directory for the pipeline
BASE_DIR = Path(__file__).resolve().parent.parent

# Data directories
DATA_DIR = BASE_DIR / "data"
SSA_DATA_DIR = Path(os.environ.get("SSA_DATA_DIR", DATA_DIR / "ssa" / "raw"))
SCB_DATA_DIR = Path(os.environ.get("SCB_DATA_DIR", DATA_DIR / "scb" / "raw"))
SSB_DATA_DIR = Path(os.environ.get("SSB_DATA_DIR", DATA_DIR / "ssb" / "raw"))
DST_DATA_DIR = Path(os.environ.get("DST_DATA_DIR", DATA_DIR / "dst" / "raw"))
OUTPUT_DIR = DATA_DIR / "output"

# Ensure directories exist
SSA_DATA_DIR.mkdir(parents=True, exist_ok=True)
SCB_DATA_DIR.mkdir(parents=True, exist_ok=True)
SSB_DATA_DIR.mkdir(parents=True, exist_ok=True)
DST_DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# USA country code
USA_COUNTRY_CODE = "US"

# Sweden country code
SWEDEN_COUNTRY_CODE = "SE"

# Norway country code
NORWAY_COUNTRY_CODE = "NO"

# Denmark country code
DENMARK_COUNTRY_CODE = "DK"

# Great Britain (England and Wales) country code
GB_ENGLAND_WALES_COUNTRY_CODE = "GB"

# ONS data directory
ONS_DATA_DIR = Path(os.environ.get("ONS_DATA_DIR", DATA_DIR / "ons" / "raw"))
ONS_DATA_DIR.mkdir(parents=True, exist_ok=True)

# Canonical CSV output path
# Every canonical statistics CSV in the output directory. A bearer's name is kept only
# when it is Known In at least one of them -- the Name Universe.
CANONICAL_CSV_PATHS = lambda: sorted(OUTPUT_DIR.glob("*_canonical.csv"))
CANONICAL_CSV_PATH = OUTPUT_DIR / "names_canonical.csv"

# NOTE: there is deliberately no SCB PxWeb API configuration here. Every path to the
# newborn-names table returns 400 (both language endpoints, GET and POST) while sibling
# levels return 200, so the fault is on SCB's side. Sweden is imported from the published
# .xlsx workbook instead -- see pipeline/fetch_scb.py and the README.


def get_database_url() -> str:
    """Get the database URL from environment."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise ValueError("DATABASE_URL environment variable is required")
    return url


def get_ssa_file_path(year: int) -> Path:
    """Get the path for a specific SSA data file."""
    return SSA_DATA_DIR / f"yob{year}.txt"


def get_scb_file_path(filename: str) -> Path:
    """Get the path for a specific SCB data file."""
    return SCB_DATA_DIR / filename
