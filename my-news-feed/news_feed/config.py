"""Addresses of all sites, and how politely they are read."""
from __future__ import annotations

from pathlib import Path

REQUEST_TIMEOUT_SECONDS = 20.0
REQUEST_DELAY_SECONDS = 0.8

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ── NASA ───────────────────────────────────────────────────────────
NASA_URL = "https://www.nasa.gov/news/recently-published/"
NASA_FEED_URL = "https://www.nasa.gov/feed/"
