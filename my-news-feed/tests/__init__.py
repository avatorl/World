"""Tests of the news feed. They never touch the user's own database."""
import tempfile
from pathlib import Path

from news_feed import database

# Set before anything else is loaded, because main.py reads the log at its start.
_folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
database.DB_PATH = Path(_folder.name) / "news.db"


def use_empty_database(test) -> None:
    """Give one test a database of its own, which is removed afterwards."""
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    test.addCleanup(folder.cleanup)
    before = database.DB_PATH
    test.addCleanup(setattr, database, "DB_PATH", before)
    database.DB_PATH = Path(folder.name) / "news.db"
