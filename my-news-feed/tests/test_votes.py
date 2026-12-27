"""Tests of the + and - buttons and of what the AI learns from them. Nothing is sent."""
import json
import sqlite3
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from news_feed import ai, database, main
from news_feed.news_feeds import find_spec
from tests import use_empty_database


class VoteTests(unittest.TestCase):
    def setUp(self) -> None:
        use_empty_database(self)
        self.spec = find_spec("nasa")
        self.store = self.spec.store
        self.client = TestClient(main.app)
        now = datetime.now(UTC)
        self.store.save_dict({"generated_at": now.isoformat(), "warnings": [], "articles": [
            {"url": f"u{i}", "title": f"Title {i}", "ai_summary": f"Summary {i}", "ai_categories": ["Transport"],
             "relevant": 0.9, "published_at": now.strftime("%Y-%m-%d %H:%M"), "scraped_at": now.isoformat()}
            for i in range(12)
        ]})

    def vote(self, count: int, vote: int = -1) -> None:
        for i in range(count):
            self.assertEqual(self.client.post("/nasa/vote", json={"url": f"u{i}", "vote": vote}).status_code, 200)

    def learn(self, *answers) -> tuple[str, list[str]]:
        """Learn with made-up AI answers. Returns the text for the log and what was sent."""
        texts = [a if isinstance(a, Exception) else json.dumps({"changes": "Changed.", "profile": a}) for a in answers]
        with patch.object(ai, "make_client"), patch.object(ai, "_ask", side_effect=texts) as ask:
            return main._learn_from_votes(self.spec), [call.args[3] for call in ask.call_args_list]

    def test_vote_closes_the_article_and_can_be_taken_back(self) -> None:
        self.vote(1, 1)
        self.assertNotIn(">Title 0<", self.client.get("/nasa").text)
        self.assertIn("+ More like this", self.client.get("/nasa?category=__hidden__").text)
        self.client.post("/nasa/unhide", json={"url": "u0"})
        self.assertEqual(self.store.load_votes(), {})
        self.assertIn(">Title 0<", self.client.get("/nasa").text)

    def test_three_low_ranked_articles_are_always_shown(self) -> None:
        payload = self.store.load_snapshot()
        for article in payload["articles"][:5]:
            article["relevant"] = 0.1
        self.store.save_dict(payload)

        def samples() -> list[str]:
            page = BeautifulSoup(self.client.get("/nasa").text, "html.parser")
            urls = [card["data-url"] for card in page.select(".news-card")]
            self.assertEqual(len(urls), len(set(urls)))     # none is shown twice
            return [card["data-url"] for card in page.select(".low-samples .news-card.nonrelevant")]

        first = samples()
        self.assertEqual(len(first), 3)
        self.assertLessEqual(set(first), {f"u{i}" for i in range(5)})
        self.assertEqual(samples(), first)                  # the same all day
        self.assertIn("Show 2 more non-relevant posts", self.client.get("/nasa").text)
        self.client.post("/nasa/vote", json={"url": first[0], "vote": -1})
        self.assertEqual(samples()[:2], first[1:])          # only the closed one is replaced
        self.assertNotIn('class="low-samples"', self.client.get("/nasa?category=__hidden__").text)

    def test_wrong_vote_is_refused(self) -> None:
        self.assertEqual(self.client.post("/nasa/vote", json={"url": "u0", "vote": 5}).status_code, 400)
        self.assertEqual(self.store.load_preferences()["hidden_urls"], [])

    def test_votes_are_learned_in_tens_and_only_once(self) -> None:
        self.vote(12)
        log, sent = self.learn("First text", "Second text")
        self.assertEqual(log, "learned from 12 votes")
        self.assertEqual([text.count("--- Vote: -") for text in sent], [10, 2])
        self.assertIn("space missions", sent[0])     # the text that the site starts with
        self.assertIn("First text", sent[1])        # the second group builds on the first
        self.assertEqual(main._get_effective_instructions(self.spec), "Second text")
        self.assertEqual(self.learn(), ("", []))
        page = self.client.get("/nasa").text
        self.assertIn("Last change", page)
        # Both groups are undone together: back to the text from before this night
        learned = main._last_learned(self.spec)
        self.assertEqual((learned["votes"], len(learned["changes"])), (12, 2))
        self.assertIn("space missions", learned["before"])

    def test_learning_uses_its_own_service(self) -> None:
        self.client.post("/api/global-settings", json={"learning_service": "openai"})
        self.vote(1)
        with patch.object(ai, "make_client") as make, patch.object(ai, "_ask", return_value='{"changes": "", "profile": "New"}'):
            main._learn_from_votes(self.spec)
        self.assertEqual(make.call_args.args[0].label, "GPT Sol")
        with patch("news_feed.main.key_is_saved", lambda app, key: key == "openai"):
            settings = self.client.get("/api/global-settings").json()
        # Each list says which company's key it needs and whether that key is saved.
        for services in (settings["ai_services"], settings["learning_services"]):
            self.assertEqual([(s["company"], s["key_saved"]) for s in services], [("Anthropic", False), ("OpenAI", True)])
        self.assertEqual((settings["ai_service"], settings["learning_service"]), ("anthropic", "openai"))

    def test_votes_outlive_their_articles(self) -> None:
        self.vote(1)
        self.store.save_dict({"articles": []})
        self.assertIn("Summary 0", self.learn("New text")[1][0])

    def test_failed_groups_stay_for_the_next_night(self) -> None:
        self.vote(12)
        log, _ = self.learn("x" * (ai.MAX_PROFILE_LENGTH + 1), "Good text")
        self.assertEqual(log, "learned from 2 votes, 10 will be tried again")
        self.assertEqual(len(self.store.load_new_votes()), 10)
        self.assertIn("try again next night", self.learn(ai.AiUnavailable("No credit."))[0])
        self.assertEqual(main._get_effective_instructions(self.spec), "Good text")
        self.assertEqual(len(self.store.load_new_votes()), 10)

    def test_change_by_the_user_wins(self) -> None:
        self.vote(1)

        def answer(*_args) -> str:
            self.client.post("/nasa/settings", json={"custom_ai_instructions": "Mine"})
            return json.dumps({"changes": "", "profile": "From the AI"})

        with patch.object(ai, "make_client"), patch.object(ai, "_ask", side_effect=answer):
            main._learn_from_votes(self.spec)
        self.assertEqual(main._get_effective_instructions(self.spec), "Mine")
        self.assertEqual(len(self.store.load_new_votes()), 1)

    def test_settings_without_text_keep_what_was_learned(self) -> None:
        self.vote(1)
        self.learn("Learned")
        self.client.post("/nasa/settings", json={"retention_days": 5})
        self.assertEqual(main._get_effective_instructions(self.spec), "Learned")

    def test_only_the_refresh_of_all_sites_learns_and_before_sorting(self) -> None:
        steps = []
        with (
            patch.object(main, "_learn_from_votes", side_effect=lambda spec: steps.append("learn") or ""),
            patch.object(main, "_collect_and_categorize", side_effect=lambda spec: steps.append("sort")),
            patch.object(main, "EXTRA_PAGES", ()),
        ):
            self.client.get("/api/refresh-feed/nasa")
            self.assertEqual(steps, ["sort"])
            self.client.get("/refresh-all")
        self.assertEqual(steps[1:3], ["learn", "sort"])

    def test_older_database_gets_the_new_table(self) -> None:
        with database.connect() as db:
            db.execute("DROP TABLE votes")
        db = sqlite3.connect(database.DB_PATH)
        db.execute("PRAGMA user_version = 1")
        db.close()
        self.vote(1)
        self.assertEqual(self.store.load_votes(), {"u0": -1})
        self.assertEqual(len(self.store.load_snapshot()["articles"]), 12)
