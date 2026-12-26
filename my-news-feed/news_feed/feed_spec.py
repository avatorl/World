"""What describes a news site, or a page of another kind, to the rest of the program."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from news_feed.feed_store import FeedStore
from news_feed.models import NewsSnapshot


@dataclass(frozen=True, slots=True)
class NewsFeedSpec:
    """Everything that makes one news site different from the others."""

    slug: str                       # URL segment, e.g. "nasa"
    label: str                      # Friendly name (header/lede)
    source_name: str                # Used in "Read on X" links
    source_url: str                 # Monitored page URL (shown as subtitle)
    collect: Callable[..., NewsSnapshot]
    system_prompt: str
    store: FeedStore
    default_custom_instructions: str = ""  # Default relevance instructions
    # Extra relevance buckets that the preferences screen exposes as
    # toggleable filters (e.g. "sports").
    # Tuple of (relevance_value, category_label_it_maps_to).
    relevance_excludes: tuple[tuple[str, str], ...] = ()
    tab: str = ""                   # Short name on the tab
    group: str = "News"             # Group of tabs it belongs to
    icon: str = ""                  # Small drawing (SVG) on the tab
    has_audio: bool = False         # Articles can have a recording to listen to
    max_age_days: int = 7           # How far back to show articles (default 7 days)

    @property
    def path(self) -> str:
        """The address of its page."""
        return f"/{self.slug}"


@dataclass(frozen=True, slots=True)
class ExtraPage:
    """A page that isn't an ordinary news site and brings its own scraper and layout."""

    slug: str
    label: str
    path: str                       # address of its page
    log_name: str                   # its name in the refresh log
    refresh: Callable[[], str]      # reads the site and returns a line for the log, starting with "ok"
    tab: str = ""
    group: str = "Community"
    icon: str = ""
