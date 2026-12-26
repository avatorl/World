"""Checks that the program starts with only its built-in sites and an empty database."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from news_feed.news_feeds import BUILT_IN_FEEDS

PACKAGE = Path(__file__).parents[1] / "news_feed"

# Opens the first pages and prints the short names of all sites.
START = """
from fastapi.testclient import TestClient
from news_feed.main import app
from news_feed.news_feeds import NEWS_FEEDS
client = TestClient(app)
assert client.get("/log").status_code == 200
for address in ("/start", "/"):
    assert client.get(address, follow_redirects=False).headers["location"] == NEWS_FEEDS[0].path
print(",".join(feed.slug for feed in NEWS_FEEDS))
"""


class BuiltInFeedTests(unittest.TestCase):
    def test_starts_with_only_the_built_in_sites(self) -> None:
        # A copy in an empty folder has no add-ons and no database yet.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            shutil.copytree(PACKAGE, Path(folder) / "news_feed", ignore=shutil.ignore_patterns("__pycache__"))
            done = subprocess.run([sys.executable, "-c", START], cwd=folder, capture_output=True, text=True)
            self.assertTrue((Path(folder) / "data" / "news.db").exists(), done.stderr)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, ",".join(feed.slug for feed in BUILT_IN_FEEDS)), done.stderr)
