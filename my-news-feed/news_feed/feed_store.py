"""Storage of the articles, preferences and votes of one news site, in the database."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

from news_feed.database import connect, load_document, put_document, save_document
from news_feed.models import NewsSnapshot

# The columns of an article. The categories are a list, saved as JSON text.
_COLUMNS = (
    "url", "title", "teaser", "full_text", "site_category", "ai_categories", "ai_summary",
    "ai_relevance", "published_at", "scraped_at", "audio_url", "relevant",
)


def put_articles(db: sqlite3.Connection, feed: str, payload: dict, saved_at: str = "") -> None:
    """Replace the saved articles of one site, as part of a larger change."""
    # WARNING: removes this site's articles. The caller passes the complete
    # new list, and both steps are saved together or not at all.
    db.execute("DELETE FROM articles WHERE feed = ?", (feed,))
    db.executemany(
        f"INSERT INTO articles (feed, position, {', '.join(_COLUMNS)}) VALUES (?, ?{', ?' * len(_COLUMNS)})",
        [
            (feed, position, *(
                json.dumps(article[name], ensure_ascii=False) if name == "ai_categories" and name in article
                else article.get(name)
                for name in _COLUMNS
            ))
            for position, article in enumerate(payload.get("articles", []))
        ],
    )
    put_document(db, f"feed/{feed}", {k: v for k, v in payload.items() if k != "articles"}, saved_at)


# How many changes of the interests are remembered for each site.
_HISTORY_LENGTH = 100


class FeedStore:
    """Reads and writes the articles, the preferences and the votes of one site."""

    def __init__(self, name: str, default_excluded: tuple[str, ...] = ()) -> None:
        self.name = name
        self.default_excluded = tuple(default_excluded)

    # ── articles ───────────────────────────────────────────────────
    def save_snapshot(self, snapshot: NewsSnapshot) -> None:
        """Save the complete list of articles, as a scraper returned it."""
        self.save_dict(snapshot.to_dict())

    def save_dict(self, payload: dict) -> None:
        """Save the complete list of articles, given as plain data."""
        with connect() as db:
            put_articles(db, self.name, payload)

    def load_snapshot(self) -> dict | None:
        """Return the saved articles, or None if the site was never read."""
        info = load_document(f"feed/{self.name}")
        if not isinstance(info, dict):
            return None
        with connect() as db:
            rows = db.execute(
                f"SELECT {', '.join(_COLUMNS)} FROM articles WHERE feed = ? ORDER BY position", (self.name,)
            ).fetchall()
        articles = [{name: row[name] for name in _COLUMNS if row[name] is not None} for row in rows]
        for article in articles:
            if "ai_categories" in article:
                article["ai_categories"] = json.loads(article["ai_categories"])
        return {**info, "articles": articles}

    # ── preferences ────────────────────────────────────────────────
    def _default_preferences(self) -> dict[str, object]:
        """The settings of a site that the user hasn't changed yet."""
        return {
            "excluded_categories": list(self.default_excluded),
            "hidden_urls": [],
            "custom_ai_instructions": None,
            "relevance_threshold": 0.5,
            "version": 4,
        }

    def _normalise_preferences(self, prefs: dict | object) -> dict[str, object]:
        """Fill in missing settings and correct values that make no sense."""
        merged = self._default_preferences()
        if isinstance(prefs, dict):
            merged.update(prefs)

        excluded = merged.get("excluded_categories") or []
        merged["excluded_categories"] = list(dict.fromkeys(
            cat for cat in excluded if isinstance(cat, str) and cat
        ))

        hidden = merged.get("hidden_urls") or []
        merged["hidden_urls"] = list(dict.fromkeys(
            url for url in hidden if isinstance(url, str) and url
        ))

        raw_instructions = merged.get("custom_ai_instructions")
        merged["custom_ai_instructions"] = (
            raw_instructions if isinstance(raw_instructions, str) else None
        )

        raw_threshold = merged.get("relevance_threshold", 0.5)
        try:
            merged["relevance_threshold"] = max(0.0, min(1.0, float(raw_threshold)))
        except (TypeError, ValueError):
            merged["relevance_threshold"] = 0.5

        raw_retention = merged.get("retention_days")
        if raw_retention is not None:
            try:
                merged["retention_days"] = max(1, int(raw_retention))
            except (TypeError, ValueError):
                merged.pop("retention_days", None)

        merged["version"] = 4
        return merged

    def load_preferences(self) -> dict:
        """Return the settings of this site."""
        return self._normalise_preferences(load_document(f"settings/{self.name}"))

    def save_preferences(self, prefs: dict) -> None:
        """Save the settings of this site."""
        save_document(f"settings/{self.name}", self._normalise_preferences(prefs))

    # ── votes ──────────────────────────────────────────────────────
    def save_vote(self, url: str, vote: int) -> None:
        """Save a + (1) or - (-1) for an article, replacing an earlier vote.

        What the AI needs to know about the article is copied, because the
        article itself may be too old and removed before the AI learns from it.
        """
        with connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO votes"
                " (feed, url, vote, title, summary, site_category, ai_categories, relevant, voted_at)"
                " SELECT feed, url, ?, title, COALESCE(NULLIF(ai_summary, ''), NULLIF(teaser, ''), full_text),"
                " site_category, ai_categories, relevant, ? FROM articles WHERE feed = ? AND url = ? LIMIT 1",
                (vote, datetime.now(UTC).isoformat(), self.name, url),
            )

    def remove_vote(self, url: str) -> None:
        """Forget the vote for an article that the user brings back."""
        with connect() as db:
            db.execute("DELETE FROM votes WHERE feed = ? AND url = ?", (self.name, url))

    def load_votes(self) -> dict[str, int]:
        """Return all votes: 1 or -1 for each article's address."""
        with connect() as db:
            rows = db.execute("SELECT url, vote FROM votes WHERE feed = ?", (self.name,)).fetchall()
        return {row["url"]: row["vote"] for row in rows}

    def load_new_votes(self) -> list[dict]:
        """Return the votes that the AI hasn't learned from yet, oldest first."""
        with connect() as db:
            rows = db.execute(
                "SELECT * FROM votes WHERE feed = ? AND learned_at IS NULL ORDER BY voted_at", (self.name,)
            ).fetchall()
        return [{**row, "ai_categories": json.loads(row["ai_categories"] or "[]")} for row in map(dict, rows)]

    def save_learned(self, votes: list[dict], prefs: dict, change: dict | None) -> None:
        """Save what the AI learned from some votes: the changed interests, and that the votes are used.

        ``change`` describes the change, for the settings window. It is None if the interests stay as they are.
        """
        now = datetime.now(UTC).isoformat()
        history = [*self.load_learning_history(), {"at": now, **change}] if change else None
        # Everything is saved together, so no vote is lost or used twice.
        with connect() as db:
            if history:
                put_document(db, f"settings/{self.name}", self._normalise_preferences(prefs))
                put_document(db, f"learning/{self.name}", history[-_HISTORY_LENGTH:])
            # A vote that the user changed in the meantime has another time, and stays new.
            db.executemany(
                "UPDATE votes SET learned_at = ? WHERE feed = ? AND url = ? AND voted_at = ?",
                [(now, self.name, vote["url"], vote["voted_at"]) for vote in votes],
            )

    def load_learning_history(self) -> list[dict]:
        """Return the last changes that the AI made to the interests, oldest first."""
        history = load_document(f"learning/{self.name}")
        return history if isinstance(history, list) else []
