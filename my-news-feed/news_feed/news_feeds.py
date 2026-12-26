"""The list of news sites.

Each ``NewsFeedSpec`` bundles the per-source scraper, storage, prompt, and
presentation metadata. ``main.py`` goes through ``NEWS_FEEDS`` and sets up the
same pages for every entry. The tabs, keys and settings follow this list too.

To add a site, add it to ``BUILT_IN_FEEDS``. The README has a guide.
"""
from __future__ import annotations

from functools import partial
from importlib import import_module
from pathlib import Path

from news_feed.ai_prompts import NASA_PROMPT
from news_feed.blogs import BLOGS, collect_blog
from news_feed.config import NASA_URL
from news_feed.feed_spec import ExtraPage, NewsFeedSpec
from news_feed.feed_store import FeedStore

BUILT_IN_FEEDS: tuple[NewsFeedSpec, ...] = (
    NewsFeedSpec(
        slug="nasa",
        label="NASA News",
        source_name="NASA",
        source_url=NASA_URL,
        collect=partial(collect_blog, BLOGS["nasa"]),
        system_prompt=NASA_PROMPT,
        store=FeedStore("nasa"),
        default_custom_instructions=(
            "I'm interested in discoveries, space missions, launches, and new "
            "spacecraft and technology.\n"
            "I'm not interested in contracts, appointments, or instructions for "
            "journalists."
        ),
        max_age_days=30,
        tab="NASA",
        icon=(
            '<svg viewBox="0 0 16 16" fill="none"><path d="M8 1.5c2.2 1.6 3 3.8 3 6v3H5v-3c0-2.2.8-4.4 3-6z" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><circle cx="8" cy="6.3" r="1.2" stroke="currentColor"/><path d="M5 8l-2 2.5V12l2-1.5M11 8l2 2.5V12l-2-1.5M8 12v2.5" stroke="currentColor" stroke-width="1.1" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        group="Science",
    ),
)

# Add-ons: any folder next to this package whose name ends with "_feeds" can bring more sites and pages.
# FEEDS are news sites, shown before the built-in ones, and PAGES are pages of another kind.
ADD_ONS = [import_module(file.parent.name) for file in sorted(Path(__file__).parents[1].glob("*_feeds/__init__.py"))]

NEWS_FEEDS: tuple[NewsFeedSpec, ...] = (
    *(feed for add_on in ADD_ONS for feed in getattr(add_on, "FEEDS", ())),
    *BUILT_IN_FEEDS,
)
EXTRA_PAGES: tuple[ExtraPage, ...] = tuple(page for add_on in ADD_ONS for page in getattr(add_on, "PAGES", ()))


def find_spec(slug: str) -> NewsFeedSpec | None:
    """Return the site with this short name, or None."""
    for spec in NEWS_FEEDS:
        if spec.slug == slug:
            return spec
    return None


def tab_groups(disabled: list[str]) -> list[tuple[str, list[NewsFeedSpec | ExtraPage]]]:
    """Return the tabs that aren't switched off, group by group."""
    groups: dict[str, list[NewsFeedSpec | ExtraPage]] = {}
    for item in (*NEWS_FEEDS, *EXTRA_PAGES):
        if item.slug not in disabled:
            groups.setdefault(item.group, []).append(item)
    return list(groups.items())
