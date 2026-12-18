"""Settings shared by every module. Read once at import time."""
import os
from datetime import date

APP_DIR = os.path.dirname(os.path.abspath(__file__))

# Read app/.env if present. A variable already set in the environment wins, so the hidden test's DATA_DIR applies.
_ENV = os.path.join(APP_DIR, ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV, encoding="utf-8-sig"):
        _key, _eq, _val = _line.strip().partition("=")
        if _eq and not _key.startswith("#") and _val.strip():
            os.environ.setdefault(_key.strip(), _val.strip())

DATA_DIR = os.path.abspath(os.environ.get("DATA_DIR", os.path.join(APP_DIR, "..", "data")))
DOCS_DIR = os.path.join(DATA_DIR, "documents")
DB_PATH = os.path.join(DATA_DIR, "database", "lanesure_claims.db")

# The scenario date (hackathon/DATA.md): "today" in any question means this day.
TODAY = date.fromisoformat(os.environ.get("SCENARIO_DATE", "2026-12-18"))

# Extraction results (OCR, vision, Whisper) are cached here by file hash, so a cold start does not redo them.
CACHE_DIR = os.environ.get("CACHE_DIR", os.path.join(APP_DIR, "..", ".cache"))
