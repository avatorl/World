"""Tests for choosing the newest Haiku and for reading its answers. Nothing is sent."""
import json
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace as Fake
from unittest.mock import MagicMock, patch

import anthropic
import httpx2

from news_feed import ai
from news_feed.ai_model import LEARNING_SERVICES, SERVICES, _memory_file, pick_latest
from news_feed.models import NewsArticle


def article(url: str) -> NewsArticle:
    return NewsArticle(url, "Title", "", "Text", "", [], "", "", "", datetime.now(UTC))


def answer(count: int, stop: str = "end_turn") -> Fake:
    entries = [{"index": i, "ai_categories": ["Transport"], "ai_summary": f"S{i}", "ai_relevance": "other", "relevant": 0.8} for i in range(count)]
    return Fake(stop_reason=stop, content=[Fake(type="thinking"), Fake(type="text", text=json.dumps({"articles": entries}))],
                usage=Fake(input_tokens=5, output_tokens=7, cache_read_input_tokens=0, cache_creation_input_tokens=0))


class AiTests(unittest.TestCase):
    def test_newest_version_wins(self) -> None:
        names = ["claude-haiku-5-9", "claude-haiku-5-10-20270101", "claude-haiku-5-10", "claude-haiku-6-preview", "claude-opus-7", "claude-3-haiku-20240307"]
        self.assertEqual(pick_latest(SERVICES["anthropic"], names), "claude-haiku-5-10")
        self.assertEqual(pick_latest(SERVICES["anthropic"], [*names, "claude-haiku-6"]), "claude-haiku-6")
        with self.assertRaises(RuntimeError):
            pick_latest(SERVICES["openai"], names)
        self.assertEqual(pick_latest(SERVICES["openai"], ["gpt-6-luna", "gpt-6.1-luna", "gpt-6.1-luna-2026-12-01", "gpt-7-sol"]), "gpt-6.1-luna")

    def test_learning_has_models_of_its_own(self) -> None:
        names = ["claude-haiku-9", "claude-sonnet-5-6", "claude-sonnet-5", "claude-opus-9", "claude-3-5-sonnet-20241022"]
        self.assertEqual(pick_latest(LEARNING_SERVICES["anthropic"], names), "claude-sonnet-5-6")
        self.assertEqual(pick_latest(LEARNING_SERVICES["openai"], ["gpt-9-luna", "gpt-6-sol", "gpt-6.1-sol", "gpt-9-astra"]), "gpt-6.1-sol")
        files = [_memory_file(s) for s in (*SERVICES.values(), *LEARNING_SERVICES.values())]
        self.assertEqual(len(set(files)), 4)    # the newest Haiku must not be remembered as the newest Sonnet

    def run_with(self, client: MagicMock, count: int, service: str = "anthropic") -> list[NewsArticle]:
        articles = [article(str(i)) for i in range(count)]
        with patch("news_feed.ai.make_client", return_value=client), patch("news_feed.ai.latest_model", return_value="claude-haiku-9"), patch("news_feed.ai.chosen_service", return_value=SERVICES[service]):
            return ai.categorize(articles, "prompt", "profile")

    def test_results_are_stored(self) -> None:
        client = MagicMock()
        client.messages.create.side_effect = [answer(10), answer(2)]
        done = self.run_with(client, 12)
        self.assertTrue(all(a.ai_summary and a.relevant == 0.8 for a in done))
        self.assertEqual(client.messages.create.call_args.kwargs["output_config"]["effort"], "low")
        self.assertEqual(ai.take_problem(), "")

    def test_openai_can_be_chosen(self) -> None:
        text = answer(3).content[1].text
        client = MagicMock()
        client.chat.completions.create.return_value = Fake(
            usage=Fake(prompt_tokens=5, completion_tokens=7),
            choices=[Fake(finish_reason="stop", message=Fake(refusal=None, content=text))])
        self.assertTrue(all(a.ai_summary for a in self.run_with(client, 3, "openai")))
        client.messages.create.assert_not_called()

    def test_incomplete_answer_is_split(self) -> None:
        client = MagicMock()
        client.messages.create.side_effect = [answer(2, "max_tokens"), answer(1), answer(1)]
        self.assertTrue(all(a.ai_summary for a in self.run_with(client, 2)))

    def test_no_connection_stops_at_once(self) -> None:
        client = MagicMock()
        client.messages.create.side_effect = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x"))
        self.run_with(client, 30)
        self.assertEqual(client.messages.create.call_count, 1)
        self.assertIn("could not be reached", ai.take_problem())

    def test_missing_key_is_explained(self) -> None:
        with patch("news_feed.ai.make_client", side_effect=RuntimeError("No key.")):
            ai.categorize([article("a")], "prompt")
        self.assertIn("No key.", ai.take_problem())


class RequestSizeTests(unittest.TestCase):
    """No request may reach 100,000 tokens, where Haiku gets more expensive."""

    def test_too_large_request_is_never_sent(self) -> None:
        from news_feed import ai
        with patch.object(ai, "latest_model") as model, patch.object(ai, "_ask_anthropic") as send:
            with self.assertRaises(ValueError):
                ai._ask(ai.chosen_service(), None, "", "ż" * (ai.MAX_REQUEST_BYTES // 2 + 1))
        model.assert_not_called()
        send.assert_not_called()

    def test_ten_huge_articles_stay_far_below_the_limit(self) -> None:
        from news_feed import ai
        from news_feed.models import NewsArticle
        huge = "🔥" * 200_000
        articles = [
            NewsArticle(url="u", title=huge, teaser=huge, full_text=text, site_category=huge, ai_categories=[],
                        ai_summary="", ai_relevance="other", published_at="", scraped_at=datetime.now(UTC))
            for text in (huge, "") for _ in range(5)
        ]
        with patch.object(ai, "_ask", return_value='{"articles": []}') as ask:
            ai._categorize_batch(None, None, articles, "", offset=0)
        self.assertLess(len(ask.call_args.args[3].encode()), ai.MAX_REQUEST_BYTES)


class FastStartTests(unittest.TestCase):
    def test_server_starts_without_loading_the_ai_libraries(self) -> None:
        import subprocess
        import sys
        code = "import sys, news_feed.main; print([n for n in ('anthropic', 'openai') if n in sys.modules])"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.strip(), "[]", done.stderr)
