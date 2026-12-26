from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
import httpx
from fastapi.testclient import TestClient

from news_feed.blogs import BLOGS, collect_blog
from news_feed import database
from tests import use_empty_database
from news_feed.main import (
    HIDDEN_CATEGORY_KEY,
    _RECAT_STATUS,
    _clear_recategorize_status,
    _set_recategorize_status,
    _scrape_and_merge,
    app,
)
from news_feed.models import NewsSnapshot
from news_feed.news_feeds import find_spec
from news_feed.text_utils import normalize_scraped_text


def _article_dict(
    *,
    url: str,
    title: str,
    ai_summary: str,
    scraped_at: datetime,
) -> dict[str, object]:
    return {
        "url": url,
        "title": title,
        "teaser": f"{title} teaser",
        "full_text": f"{title} full text",
        "site_category": "General",
        "ai_categories": ["General"],
        "ai_summary": ai_summary,
        "ai_relevance": "other",
        "published_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M"),
        "scraped_at": scraped_at.isoformat(),
        "audio_url": "",
    }


class NewsFeedInteractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = find_spec("nasa")
        assert self.spec is not None
        use_empty_database(self)
        # Opening a feed without saved articles collects them. Tests must not
        # read the real site or use the paid AI.
        collect = patch("news_feed.main._collect_and_categorize")
        # These tests are about the closed section, so no article is taken out of it.
        samples = patch("news_feed.main.LOW_RANKED_SAMPLES", 0)
        samples.start()
        self.addCleanup(samples.stop)
        collect.start()
        self.addCleanup(collect.stop)
        self.client = TestClient(app)
        _clear_recategorize_status(self.spec.slug)

    def tearDown(self) -> None:
        self.client.close()
        _clear_recategorize_status(self.spec.slug)

    def test_hidden_posts_category_renders_hidden_articles_only_on_demand(self) -> None:
        now = datetime.now(UTC)
        visible = _article_dict(
            url="https://example.com/visible",
            title="Visible headline",
            ai_summary="Visible summary",
            scraped_at=now,
        )
        hidden = _article_dict(
            url="https://example.com/hidden",
            title="Hidden headline",
            ai_summary="Hidden summary",
            scraped_at=now - timedelta(days=30),
        )
        hidden_nonrelevant = _article_dict(
            url="https://example.com/hidden-nonrelevant",
            title="Hidden nonrelevant headline",
            ai_summary="Hidden nonrelevant summary",
            scraped_at=now,
        )
        visible["ai_categories"] = ["Featured"]
        hidden["ai_categories"] = ["Other"]
        hidden_nonrelevant["ai_categories"] = ["Other"]
        hidden_nonrelevant["relevant"] = 0.2
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [visible, hidden, hidden_nonrelevant],
            "warnings": [],
        })
        self.spec.store.save_preferences({
            "excluded_categories": ["Other"],
            "hidden_urls": [hidden["url"], hidden_nonrelevant["url"]],
        })

        response = self.client.get("/nasa")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Hidden posts (1)", response.text)
        self.assertIn("Visible headline", response.text)
        self.assertNotIn('data-url="https://example.com/hidden"', response.text)

        hidden_response = self.client.get(f"/nasa?category={HIDDEN_CATEGORY_KEY}")
        self.assertEqual(hidden_response.status_code, 200)
        self.assertIn("Hidden headline", hidden_response.text)
        self.assertIn("badge-hidden", hidden_response.text)
        self.assertIn("Show 1 non-relevant post", hidden_response.text)

    def test_vote_endpoint_persists_hidden_url(self) -> None:
        response = self.client.post("/nasa/vote", json={"url": "https://example.com/hide-me", "vote": 1})
        self.assertEqual(response.status_code, 200)
        prefs = self.spec.store.load_preferences()
        self.assertIn("https://example.com/hide-me", prefs["hidden_urls"])

    def test_scrape_and_merge_preserves_existing_articles(self) -> None:
        now = datetime.now(UTC)
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [
                _article_dict(
                    url="https://example.com/existing",
                    title="Existing story",
                    ai_summary="Existing summary",
                    scraped_at=now,
                ),
            ],
            "warnings": [],
        })

        original_collect = self.spec.collect
        object.__setattr__(
            self.spec,
            "collect",
            lambda known_urls=frozenset(), max_age_days=None: NewsSnapshot(
                generated_at=now,
                articles=[],
                warnings=[],
            ),
        )
        try:
            _scrape_and_merge(self.spec, run_ai=False)
        finally:
            object.__setattr__(self.spec, "collect", original_collect)

        snapshot = self.spec.store.load_snapshot()
        self.assertEqual(len(snapshot["articles"]), 1)
        self.assertEqual(snapshot["articles"][0]["title"], "Existing story")

    def test_scrape_and_merge_replaces_textless_existing_articles(self) -> None:
        now = datetime.now(UTC)
        existing = _article_dict(
            url="https://example.com/existing",
            title="Existing story",
            ai_summary="Existing summary",
            scraped_at=now,
        )
        existing["teaser"] = ""
        existing["full_text"] = ""
        existing["ai_summary"] = "Kept AI summary"
        existing["ai_categories"] = ["Featured"]
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [existing],
            "warnings": [],
        })

        replacement = NewsSnapshot(
            generated_at=now,
            articles=[],
            warnings=[],
        )
        replacement.articles.append(
            type("ArticleStub", (), {
                "url": "https://example.com/existing",
                "to_dict": lambda self=None: {
                    **existing,
                    "teaser": "Replacement teaser",
                    "full_text": "Replacement full text",
                },
            })()
        )

        original_collect = self.spec.collect
        object.__setattr__(
            self.spec,
            "collect",
            lambda known_urls=frozenset(), max_age_days=None: replacement,
        )
        try:
            _scrape_and_merge(self.spec, run_ai=False)
        finally:
            object.__setattr__(self.spec, "collect", original_collect)

        snapshot = self.spec.store.load_snapshot()
        self.assertEqual(len(snapshot["articles"]), 1)
        self.assertEqual(snapshot["articles"][0]["teaser"], "Replacement teaser")
        self.assertEqual(snapshot["articles"][0]["full_text"], "Replacement full text")
        self.assertEqual(snapshot["articles"][0]["ai_summary"], "Kept AI summary")
        self.assertEqual(snapshot["articles"][0]["ai_categories"], ["Featured"])

    def test_news_page_formats_snapshot_timestamp_and_normalizes_scraped_text(self) -> None:
        generated_at = datetime(2026, 4, 18, 8, 3, tzinfo=UTC)
        article = _article_dict(
            url="https://example.com/broken",
            title="Broken text story",
            ai_summary="Summary",
            scraped_at=generated_at,
        )
        article["full_text"] = "W badaniu wzięło udział 1599 osób\n, a ankieta obejmowała ponad 25 pytań."
        self.spec.store.save_dict({
            "generated_at": generated_at.isoformat(),
            "articles": [article],
            "warnings": [],
        })

        response = self.client.get("/nasa")
        self.assertEqual(response.status_code, 200)
        self.assertRegex(response.text, r"\b\d{4}-\d{2}-\d{2} \d{2}:\d{2}\b")
        self.assertNotIn("Snapshot generated:", response.text)
        self.assertIn(
            "W badaniu wzięło udział 1599 osób, a ankieta obejmowała ponad 25 pytań.",
            response.text,
        )

    def test_news_page_renders_article_paragraphs(self) -> None:
        generated_at = datetime(2026, 4, 18, 8, 3, tzinfo=UTC)
        article = _article_dict(
            url="https://example.com/paragraphs",
            title="Paragraph story",
            ai_summary="Summary",
            scraped_at=generated_at,
        )
        article["full_text"] = "Pierwszy akapit.\n\nDrugi akapit."
        self.spec.store.save_dict({
            "generated_at": generated_at.isoformat(),
            "articles": [article],
            "warnings": [],
        })

        response = self.client.get("/nasa")
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.text, "html.parser")
        paragraphs = soup.select(".article-text p")
        self.assertEqual(len(paragraphs), 2)
        self.assertEqual(paragraphs[0].get_text(strip=True), "Pierwszy akapit.")
        self.assertEqual(paragraphs[1].get_text(strip=True), "Drugi akapit.")

    def test_news_page_renders_recategorization_status_in_header(self) -> None:
        _set_recategorize_status(self.spec.slug, "running", "⏳ Re-categorizing…")
        response = self.client.get("/nasa")
        self.assertEqual(response.status_code, 200)
        self.assertIn("⏳ Re-categorizing…", response.text)
        self.assertIn("status-running", response.text)

    def test_stale_recategorization_status_is_cleared(self) -> None:
        _RECAT_STATUS[self.spec.slug] = {
            "state": "running",
            "message": "⏳ Re-categorizing…",
            "updated_at": (datetime.now(UTC) - timedelta(hours=2)).isoformat(),
        }

        response = self.client.get("/nasa/recategorize-status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "idle")

    def test_settings_can_restart_stale_recategorization(self) -> None:
        _RECAT_STATUS[self.spec.slug] = {
            "state": "running",
            "message": "⏳ Re-categorizing…",
            "updated_at": (datetime.now(UTC) - timedelta(hours=2)).isoformat(),
        }

        with patch("news_feed.main._recategorize_saved", return_value=None) as recategorize_mock:
            response = self.client.post("/nasa/settings", json={
                "custom_ai_instructions": "Focus on transport",
                "relevance_threshold": 0.65,
                "recategorize": True,
            })

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["recategorize_started"])
        self.assertEqual(payload["recategorize_status"]["state"], "running")
        recategorize_mock.assert_called_once()

    def test_settings_get_includes_retention_days(self) -> None:
        self.spec.store.save_preferences({
            "retention_days": 14,
        })

        response = self.client.get("/nasa/settings")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["retention_days"], 14)

    def test_settings_save_prunes_posts_older_than_retention(self) -> None:
        now = datetime.now(UTC)
        recent = _article_dict(
            url="https://example.com/recent",
            title="Recent story",
            ai_summary="Recent summary",
            scraped_at=now,
        )
        expired = _article_dict(
            url="https://example.com/expired",
            title="Expired story",
            ai_summary="Expired summary",
            scraped_at=now,
        )
        recent["published_at"] = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
        expired["published_at"] = (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M")
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [recent, expired],
            "warnings": [],
        })

        response = self.client.post("/nasa/settings", json={
            "custom_ai_instructions": "Focus on transport",
            "relevance_threshold": 0.65,
            "retention_days": 7,
            "recategorize": False,
        })

        self.assertEqual(response.status_code, 200)
        prefs = self.spec.store.load_preferences()
        self.assertEqual(prefs["retention_days"], 7)
        snapshot = self.spec.store.load_snapshot()
        self.assertEqual([article["url"] for article in snapshot["articles"]], [recent["url"]])

    def test_news_page_prunes_articles_by_published_date_retention(self) -> None:
        now = datetime.now(UTC)
        fresh = _article_dict(
            url="https://example.com/fresh",
            title="Fresh story",
            ai_summary="Fresh summary",
            scraped_at=now - timedelta(days=20),
        )
        expired = _article_dict(
            url="https://example.com/expired-visible",
            title="Expired visible story",
            ai_summary="Expired visible summary",
            scraped_at=now,
        )
        fresh["published_at"] = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
        expired["published_at"] = (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M")
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [fresh, expired],
            "warnings": [],
        })
        self.spec.store.save_preferences({
            "retention_days": 7,
        })

        response = self.client.get("/nasa")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Fresh story", response.text)
        self.assertNotIn("Expired visible story", response.text)
        snapshot = self.spec.store.load_snapshot()
        self.assertEqual([article["url"] for article in snapshot["articles"]], [fresh["url"]])

    def test_scrape_and_merge_prunes_expired_cache_and_forwards_retention(self) -> None:
        now = datetime.now(UTC)
        kept = _article_dict(
            url="https://example.com/kept",
            title="Kept story",
            ai_summary="Kept summary",
            scraped_at=now,
        )
        expired = _article_dict(
            url="https://example.com/expired-cache",
            title="Expired cache story",
            ai_summary="Expired cache summary",
            scraped_at=now - timedelta(days=10),
        )
        expired["published_at"] = ""
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [kept, expired],
            "warnings": [],
        })
        self.spec.store.save_preferences({
            "retention_days": 5,
        })

        captured: dict[str, object] = {}
        original_collect = self.spec.collect

        def _collect_stub(*, known_urls: frozenset[str] = frozenset(), max_age_days: int | None = None) -> NewsSnapshot:
            captured["known_urls"] = known_urls
            captured["max_age_days"] = max_age_days
            return NewsSnapshot(generated_at=now, articles=[], warnings=[])

        object.__setattr__(self.spec, "collect", _collect_stub)
        try:
            _scrape_and_merge(self.spec, run_ai=False)
        finally:
            object.__setattr__(self.spec, "collect", original_collect)

        self.assertEqual(captured["max_age_days"], 5)
        self.assertEqual(captured["known_urls"], frozenset({kept["url"]}))
        snapshot = self.spec.store.load_snapshot()
        self.assertEqual([article["url"] for article in snapshot["articles"]], [kept["url"]])

    def test_category_count_ignores_nonrelevant_cards(self) -> None:
        now = datetime.now(UTC)
        relevant = _article_dict(
            url="https://example.com/relevant",
            title="Relevant story",
            ai_summary="Relevant summary",
            scraped_at=now,
        )
        hidden_in_nonrelevant = _article_dict(
            url="https://example.com/nonrelevant",
            title="Nonrelevant story",
            ai_summary="Nonrelevant summary",
            scraped_at=now,
        )
        relevant["ai_categories"] = ["General"]
        hidden_in_nonrelevant["ai_categories"] = ["General"]
        relevant["relevant"] = 0.9
        hidden_in_nonrelevant["relevant"] = 0.2
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [relevant, hidden_in_nonrelevant],
            "warnings": [],
        })
        self.spec.store.save_preferences({
            "relevance_threshold": 0.5,
        })

        response = self.client.get("/nasa")
        self.assertEqual(response.status_code, 200)
        self.assertIn("General (1)", response.text)
        self.assertIn("Show 1 non-relevant post", response.text)
        self.assertNotIn("General (2)", response.text)

    def test_hidden_posts_category_uses_toggle_for_nonrelevant_posts(self) -> None:
        now = datetime.now(UTC)
        hidden_nonrelevant = _article_dict(
            url="https://example.com/hidden-nonrelevant",
            title="Hidden nonrelevant story",
            ai_summary="Hidden nonrelevant summary",
            scraped_at=now,
        )
        hidden_nonrelevant["ai_categories"] = ["General"]
        hidden_nonrelevant["relevant"] = 0.2
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [hidden_nonrelevant],
            "warnings": [],
        })
        self.spec.store.save_preferences({
            "hidden_urls": [hidden_nonrelevant["url"]],
            "relevance_threshold": 0.5,
        })

        response = self.client.get(f"/nasa?category={HIDDEN_CATEGORY_KEY}")
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="nonrelevant-section"', response.text)
        self.assertNotIn('id="nonrelevant-section" class="nonrelevant-section" open', response.text)
        self.assertIn('data-show-label="Show 1 non-relevant post"', response.text)
        self.assertIn('data-hide-label="Hide 1 non-relevant post"', response.text)

    def test_nonrelevant_toggle_includes_show_and_hide_labels(self) -> None:
        now = datetime.now(UTC)
        nonrelevant = _article_dict(
            url="https://example.com/nonrelevant-toggle",
            title="Toggle label story",
            ai_summary="Toggle label summary",
            scraped_at=now,
        )
        nonrelevant["ai_categories"] = ["General"]
        nonrelevant["relevant"] = 0.2
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [nonrelevant],
            "warnings": [],
        })
        self.spec.store.save_preferences({
            "relevance_threshold": 0.5,
        })

        response = self.client.get("/nasa")
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-show-label="Show 1 non-relevant post"', response.text)
        self.assertIn('data-hide-label="Hide 1 non-relevant post"', response.text)

    def test_other_categories_bucket_is_selected_for_selected_nested_category(self) -> None:
        now = datetime.now(UTC)
        featured = _article_dict(
            url="https://example.com/featured",
            title="Featured story",
            ai_summary="Featured summary",
            scraped_at=now,
        )
        nested = _article_dict(
            url="https://example.com/nested",
            title="Nested story",
            ai_summary="Nested summary",
            scraped_at=now,
        )
        featured["ai_categories"] = ["Featured"]
        nested["ai_categories"] = ["Other"]
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [featured, nested],
            "warnings": [],
        })
        self.spec.store.save_preferences({
            "excluded_categories": ["Other"],
        })

        response = self.client.get("/nasa?category=Other")
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.text, "html.parser")
        summary = soup.select_one("#other-categories-bucket > summary")
        self.assertIsNotNone(summary)
        self.assertIn("on", summary.get("class", []))
        self.assertEqual(summary.get_text(" ", strip=True), "Other categories (1)")
        self.assertIn('href="/nasa?category=Other"', response.text)

    def test_other_categories_bucket_includes_close_handlers(self) -> None:
        now = datetime.now(UTC)
        featured = _article_dict(
            url="https://example.com/featured-close",
            title="Featured close story",
            ai_summary="Featured close summary",
            scraped_at=now,
        )
        nested = _article_dict(
            url="https://example.com/nested-close",
            title="Nested close story",
            ai_summary="Nested close summary",
            scraped_at=now,
        )
        featured["ai_categories"] = ["Featured"]
        nested["ai_categories"] = ["Other"]
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [featured, nested],
            "warnings": [],
        })
        self.spec.store.save_preferences({
            "excluded_categories": ["Other"],
        })

        response = self.client.get("/nasa")
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.text, "html.parser")
        self.assertIsNotNone(soup.select_one("#other-categories-bucket"))
        self.assertIn("otherCategoriesBucket.open = false;", response.text)
        self.assertIn("event.key === 'Escape' && otherCategoriesBucket && otherCategoriesBucket.open", response.text)

    def test_settings_recategorize_starts_background_status(self) -> None:
        now = datetime.now(UTC)
        self.spec.store.save_dict({
            "generated_at": now.isoformat(),
            "articles": [
                _article_dict(
                    url="https://example.com/existing",
                    title="Existing story",
                    ai_summary="Existing summary",
                    scraped_at=now,
                ),
            ],
            "warnings": [],
        })

        with patch("news_feed.main._recategorize_saved", return_value=None) as recategorize_mock:
            response = self.client.post("/nasa/settings", json={
                "custom_ai_instructions": "Focus on transport",
                "relevance_threshold": 0.65,
                "recategorize": True,
            })

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["recategorize"])
        self.assertTrue(payload["recategorize_started"])
        self.assertEqual(payload["recategorize_status"]["state"], "running")
        recategorize_mock.assert_called_once()

        status_response = self.client.get("/nasa/recategorize-status")
        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(status_response.json()["state"], "success")

    def test_interactive_focus_styles_use_modern_focus_ring(self) -> None:
        styles_path = Path(__file__).resolve().parents[1] / "news_feed" / "static" / "styles.css"
        styles = styles_path.read_text(encoding="utf-8")

        for expected in (
            "--focus-ring:",
            "--focus-ring-strong:",
            ".site-nav .nav-links a:focus-visible",
            ".site-nav .nav-links a:focus-visible {\n  outline: none;\n  color: var(--text);",
            "border-bottom-color: transparent;",
            ".nav-action:focus-visible",
            ".btn:focus-visible",
            ".chip:focus-visible",
            ".chip:focus-visible,\n.old-bucket summary:focus-visible {\n  outline: none;\n  border-color: #93c5fd;\n  color: var(--text);",
            ".old-bucket summary:focus-visible",
            ".star-btn:focus-visible",
            ".badge:focus-visible",
            ".badge:focus-visible {\n  outline: none;\n  color: var(--text);\n  border-color: #93c5fd;",
            ".read-more-btn:focus-visible",
            ".btn-audio:focus-visible",
            ".open-source-btn:focus-visible",
            ".vote-btn:focus-visible",
            ".restore-btn:focus-visible",
            ".settings-dialog textarea:focus-visible",
            ".settings-number-input:focus-visible",
            ".settings-textarea:focus-visible",
            ".gs-input:focus-visible",
            ".help-modal .close-btn:focus-visible",
            "outline: none;",
            "box-shadow: var(--focus-ring)",
            "box-shadow: var(--focus-ring-strong)",
            ".news-card.card-selected {\n  border-color: #2563eb;",
            ".news-card:focus,\n.news-card:focus-visible {\n  outline: none;",
            ".topic-group.topic-selected {\n  border-color: #2563eb;",
            ".topic-group:focus,\n.topic-group:focus-visible {\n  outline: none;",
        ):
            self.assertIn(expected, styles)

        self.assertNotIn(".news-card.card-selected,\n.news-card:focus", styles)
        self.assertNotIn(".topic-group.topic-selected,\n.topic-group:focus", styles)
        self.assertNotIn(".site-nav .nav-links a:focus-visible {\n  outline: none;\n  color: var(--accent);", styles)
        self.assertNotIn(".chip:focus-visible,\n.old-bucket summary:focus-visible {\n  outline: none;\n  border-color: var(--accent);", styles)

    def _damage(self, name: str) -> None:
        """Save something unreadable, as a mistake in a database viewer would."""
        with database.connect() as db:
            db.execute("INSERT OR REPLACE INTO documents VALUES (?, '{not-json', '')", (name,))

    def test_corrupt_news_snapshot_returns_none(self) -> None:
        self._damage("feed/nasa")
        self.assertIsNone(self.spec.store.load_snapshot())

    def test_corrupt_news_preferences_use_defaults(self) -> None:
        self._damage("settings/nasa")
        prefs = self.spec.store.load_preferences()
        self.assertEqual(prefs["excluded_categories"], list(self.spec.store.default_excluded))
        self.assertEqual(prefs["hidden_urls"], [])
        self.assertEqual(prefs["relevance_threshold"], 0.5)

    def test_failed_save_changes_nothing(self) -> None:
        self.spec.store.save_dict({"generated_at": "before", "warnings": [], "articles": [{"url": "a"}]})
        with self.assertRaises(Exception):
            self.spec.store.save_dict({"generated_at": "after", "warnings": [], "articles": [{"url": "b"}, {"url": object()}]})
        saved = self.spec.store.load_snapshot()
        self.assertEqual((saved["generated_at"], saved["articles"]), ("before", [{"url": "a"}]))

    def test_vote_and_category_star_preserve_each_other_preferences(self) -> None:
        hide_response = self.client.post("/nasa/vote", json={"url": "https://example.com/hidden", "vote": -1})
        star_response = self.client.post("/nasa/categories/star", json={"category": "General"})

        self.assertEqual(hide_response.status_code, 200)
        self.assertEqual(star_response.status_code, 200)
        prefs = self.spec.store.load_preferences()
        self.assertIn("https://example.com/hidden", prefs["hidden_urls"])
        self.assertIn("General", prefs["excluded_categories"])


class FeedReadingTests(unittest.TestCase):
    def test_nasa_is_read_only_from_its_feed(self) -> None:
        """The text comes from the feed, the picture of the day is left out, and no article page is opened."""
        now = datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S +0000")
        item = "<item><title>{0}</title><link>https://example.com/{0}</link><pubDate>" + now + "</pubDate><category>{1}</category><content:encoded><![CDATA[<nav><p>A menu that nobody wants to read</p></nav><p>The full text of the article.</p>]]></content:encoded></item>"
        feed = '<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>' + item.format("Rover", "Mars") + item.format("Picture", "APOD") + "</channel></rss>"
        opened = []

        def answer(request: httpx.Request) -> httpx.Response:
            opened.append(str(request.url))
            return httpx.Response(200, text=feed)

        blog = replace(BLOGS["nasa"], connect=lambda name: httpx.Client(transport=httpx.MockTransport(answer)))
        with patch("news_feed.http_client.time.sleep"):
            snapshot = collect_blog(blog)
        self.assertEqual([(a.title, a.full_text) for a in snapshot.articles], [("Rover", "The full text of the article.")])
        self.assertEqual((opened, snapshot.warnings), ([blog.feed_url], []))


class ScrapedTextNormalizationTests(unittest.TestCase):
    def test_normalize_scraped_text_collapses_inline_breaks_before_punctuation(self) -> None:
        self.assertEqual(
            normalize_scraped_text("W badaniu wzięło udział 1599 osób\n, a ankieta\nobejmowała pytania."),
            "W badaniu wzięło udział 1599 osób, a ankieta obejmowała pytania.",
        )

    def test_normalize_scraped_text_preserves_tab_separated_paragraphs(self) -> None:
        self.assertEqual(
            normalize_scraped_text("\t Pierwszy akapit.\tDrugi akapit.\tTrzeci akapit."),
            "Pierwszy akapit.\n\nDrugi akapit.\n\nTrzeci akapit.",
        )


if __name__ == "__main__":
    unittest.main()
