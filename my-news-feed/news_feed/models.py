"""The kinds of data that travel through the program: news articles."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime


@dataclass(slots=True)
class NewsArticle:
    """One news article. The fields that start with "ai_", and "relevant", are filled in by the AI."""

    url: str
    title: str
    teaser: str
    full_text: str
    site_category: str
    ai_categories: list[str]
    ai_summary: str
    ai_relevance: str  # quality_of_life / sports / crime_routine / crime_critical / other
    published_at: str
    scraped_at: datetime
    audio_url: str = ""
    relevant: float = 1.0  # 0.0–1.0 relevance score from AI; filtered by threshold

    def to_dict(self) -> dict[str, object]:
        """Return the same as plain data, with dates as text, ready to be saved."""
        data = asdict(self)
        data["scraped_at"] = self.scraped_at.isoformat()
        return data


@dataclass(slots=True)
class NewsSnapshot:
    """The result of one reading of a news site."""

    generated_at: datetime
    articles: list[NewsArticle]
    warnings: list[str]

    def to_dict(self) -> dict[str, object]:
        """Return the same as plain data, with dates as text, ready to be saved."""
        return {
            "generated_at": self.generated_at.isoformat(),
            "articles": [a.to_dict() for a in self.articles],
            "warnings": self.warnings,
        }
