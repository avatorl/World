"""The database: one SQLite file with all articles and settings.

SQLite is part of Python, so nothing has to be installed or started. The file
can be opened with any SQLite viewer.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from news_feed.config import PROJECT_ROOT

DB_PATH = PROJECT_ROOT / "data" / "news.db"

# Raise this number together with a change of the tables.
_VERSION = 2
_TABLES = """
PRAGMA journal_mode = WAL;                -- pages can be read while a refresh saves
CREATE TABLE IF NOT EXISTS documents (    -- settings, logs and other small things
    name TEXT PRIMARY KEY, value TEXT NOT NULL, saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS articles (     -- the articles of all news sites
    feed TEXT NOT NULL, position INTEGER NOT NULL,
    url TEXT, title TEXT, teaser TEXT, full_text TEXT, site_category TEXT,
    ai_categories TEXT, ai_summary TEXT, ai_relevance TEXT, relevant REAL,
    published_at TEXT, scraped_at TEXT, audio_url TEXT,
    PRIMARY KEY (feed, position)
);
CREATE TABLE IF NOT EXISTS votes (        -- the user's + and - on articles, from which the AI learns
    feed TEXT NOT NULL, url TEXT NOT NULL, vote INTEGER NOT NULL,       -- vote: 1 is +, -1 is -
    title TEXT, summary TEXT, site_category TEXT, ai_categories TEXT, relevant REAL,
    voted_at TEXT NOT NULL, learned_at TEXT,                            -- learned_at: empty until the AI has used it
    PRIMARY KEY (feed, url)
);
"""


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open the database. Changes are saved together at the end, or not at all
    if something goes wrong, so a crash can't leave half of them behind."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        # A new, empty file gets its tables first, and an older one those that it lacks.
        if db.execute("PRAGMA user_version").fetchone()[0] < _VERSION:
            db.executescript(f"{_TABLES} PRAGMA user_version = {_VERSION};")
        with db:
            yield db
    finally:
        db.close()


def put_document(db: sqlite3.Connection, name: str, value: object, saved_at: str = "") -> None:
    """Save a document as part of a larger change."""
    db.execute(
        "INSERT OR REPLACE INTO documents VALUES (?, ?, ?)",
        (name, json.dumps(value, ensure_ascii=False), saved_at or datetime.now(UTC).isoformat()),
    )


def save_document(name: str, value: object) -> None:
    """Save settings or other small data under a name, replacing the old value."""
    with connect() as db:
        put_document(db, name, value)


def load_document(name: str) -> object | None:
    """Return what was saved under a name, or None."""
    with connect() as db:
        row = db.execute("SELECT value FROM documents WHERE name = ?", (name,)).fetchone()
    try:
        return json.loads(row["value"]) if row else None
    except ValueError:  # changed by hand and no longer readable
        return None


def document_saved_at(name: str) -> datetime | None:
    """Return when a document was saved, or None if there is none."""
    with connect() as db:
        row = db.execute("SELECT saved_at FROM documents WHERE name = ?", (name,)).fetchone()
    return datetime.fromisoformat(row["saved_at"]) if row else None
