"""FastAPI app for the personal news portal.

It shows the pages, reacts to their buttons and carries out the refreshes. The
World app starts it and shows its pages. All news
sites share one page, set up from the list in ``news_feeds.py``.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path
from threading import Lock, Thread

import uvicorn
from fastapi import BackgroundTasks, Body, FastAPI, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from news_feed.ai import (
    MAX_PROFILE_LENGTH,
    AiUnavailable,
    categorize,
    get_and_reset_usage,
    learn_interests,
    take_problem,
)
from news_feed.ai_model import APP, LEARNING_SERVICES, SERVICES, Service, chosen_learning_service, chosen_service, remembered_model
from news_feed.models import NewsArticle
from news_feed.database import load_document, save_document
from news_feed.feed_spec import NewsFeedSpec
from news_feed.news_feeds import ADD_ONS, EXTRA_PAGES, NEWS_FEEDS, find_spec, tab_groups
from news_feed.read_encrypted_key import key_is_saved
from news_feed.text_utils import format_local_timestamp, normalize_scraped_text

logger = logging.getLogger(__name__)

PACKAGE_ROOT = Path(__file__).resolve().parent
# How many low-ranked articles each site shows, so that the user can check what the AI puts aside.
LOW_RANKED_SAMPLES = 3
HIDDEN_CATEGORY_KEY = "__hidden__"
HIDDEN_CATEGORY_LABEL = "Hidden posts"

app = FastAPI(title="Personal news portal")
app.mount("/static", StaticFiles(directory=PACKAGE_ROOT / "static"), name="static")
# Add-ons can have their own folder with templates.
templates = Jinja2Templates(directory=[
    PACKAGE_ROOT / "templates",
    *(Path(add_on.__file__).parent / "templates" for add_on in ADD_ONS),
])
templates.env.globals["cache_v"] = str(int(time.time()))
# The tabs that are switched on, and all sites for the settings window.
templates.env.globals["get_tab_groups"] = lambda: tab_groups(load_global_settings().get("disabled_feeds", []))
templates.env.globals["all_sites"] = (*NEWS_FEEDS, *EXTRA_PAGES)
_RECAT_STATUS_LOCK = Lock()
_PREFERENCES_LOCK = Lock()
_RECAT_STATUS: dict[str, dict[str, str]] = {}
_RECAT_STATUS_STALE_AFTER = timedelta(minutes=30)


# ── Global settings ──────────────────────────────────────────────────

def load_global_settings() -> dict[str, object]:
    """Return the settings that apply to all sites: the AI service and the sites switched off."""
    settings = load_document("settings/global")
    return settings if isinstance(settings, dict) else {}


def save_global_settings(settings: dict[str, object]) -> None:
    """Save the settings that apply to all sites."""
    save_document("settings/global", settings)


# ── Global refresh state ─────────────────────────────────────────────
_REFRESH_LOG_MAX = 50
_REFRESH_STATE_LOCK = Lock()
_REFRESH_STATE: dict[str, object] = {
    "running": False,
    "started_at": None,
    "last_completed_at": None,
    "last_status": None,
    "last_feeds": {},
    "last_duration_seconds": None,
}
_REFRESH_LOG: list[dict] = []


def _remember_last_refresh(entry: dict) -> None:
    """Keep the result of the last refresh, which the pages ask for."""
    with _REFRESH_STATE_LOCK:
        _REFRESH_STATE["last_completed_at"] = entry.get("completed_at")
        _REFRESH_STATE["last_status"] = entry.get("status")
        _REFRESH_STATE["last_feeds"] = entry.get("feeds", {})
        _REFRESH_STATE["last_duration_seconds"] = entry.get("duration_seconds")


def _load_refresh_log() -> None:
    """Read the results of earlier refreshes when the server starts."""
    global _REFRESH_LOG
    saved = load_document("refresh-log")
    _REFRESH_LOG = saved[-_REFRESH_LOG_MAX:] if isinstance(saved, list) else []
    if _REFRESH_LOG:
        _remember_last_refresh(_REFRESH_LOG[-1])


def _append_refresh_log(entry: dict) -> None:
    """Add a result to the log and drop the oldest ones."""
    global _REFRESH_LOG
    _REFRESH_LOG.append(entry)
    if len(_REFRESH_LOG) > _REFRESH_LOG_MAX:
        _REFRESH_LOG = _REFRESH_LOG[-_REFRESH_LOG_MAX:]
    save_document("refresh-log", _REFRESH_LOG)


_load_refresh_log()


# ── AI-enriched news feeds (registry-driven) ─────────────────────────

def _get_effective_instructions(spec: NewsFeedSpec) -> str:
    """Return custom AI instructions: user override if set, else spec default."""
    prefs = spec.store.load_preferences()
    override = prefs.get("custom_ai_instructions")
    if isinstance(override, str):
        return override
    return spec.default_custom_instructions


def _learn_from_votes(spec: NewsFeedSpec) -> str:
    """Let the AI adjust the interests of a site to the user's new + and - votes.

    Returns a few words for the log, or "" if there were no new votes.
    """
    votes = spec.store.load_new_votes()
    if not votes:
        return ""
    run = datetime.now(UTC).isoformat()  # marks the changes of this night as belonging together

    def save(before: str, after: str, changes: str, used: list[dict]) -> bool:
        """Save the new text, unless the user has changed the old one in the meantime."""
        # WARNING: replaces the text that the user can also edit. The former one is
        # kept in the history, and the settings window can put it back.
        with _PREFERENCES_LOCK:
            if _get_effective_instructions(spec) != before:
                return False
            change = {"run": run, "before": before, "after": after, "changes": changes, "votes": len(used)} if after != before else None
            prefs = {**spec.store.load_preferences(), "custom_ai_instructions": after}
            spec.store.save_learned(used, prefs, change)
        return True

    threshold = spec.store.load_preferences()["relevance_threshold"]
    try:
        used = learn_interests(spec.label, votes, threshold, lambda: _get_effective_instructions(spec), save)
    except AiUnavailable as exc:
        logger.warning("Votes for %s wait for the next night: %s", spec.slug, exc)
        return "the AI could not learn from your votes and will try again next night"
    text = f"learned from {used} vote{'s' if used != 1 else ''}"
    waiting = len(votes) - used
    return f"{text}, {waiting} will be tried again" if waiting else text


def _last_learned(spec: NewsFeedSpec) -> dict | None:
    """Return what the AI changed in the interests the last time, all groups of votes together."""
    history = spec.store.load_learning_history()
    if not history:
        return None
    steps = [step for step in history if step.get("run") == history[-1].get("run")]
    return {
        "at": format_local_timestamp(steps[-1].get("at")),
        "votes": sum(step.get("votes", 0) for step in steps),
        "changes": [step.get("changes", "") for step in steps],
        "before": steps[0].get("before", ""),
    }


def _article_for_ai(saved: dict) -> NewsArticle:
    """Turn a saved article back into an object, with its AI fields empty."""
    return NewsArticle(
        url=saved.get("url", ""),
        title=saved.get("title", ""),
        teaser=saved.get("teaser", ""),
        full_text=saved.get("full_text", ""),
        site_category=saved.get("site_category", ""),
        ai_categories=[],
        ai_summary="",
        ai_relevance="other",
        published_at=saved.get("published_at", ""),
        scraped_at=datetime.fromisoformat(saved["scraped_at"]) if saved.get("scraped_at") else datetime.now(UTC),
        audio_url=saved.get("audio_url", ""),
        relevant=1.0,
    )


def _scrape_and_merge(spec: NewsFeedSpec, *, run_ai: bool) -> None:
    """Scrape new articles, optionally categorize them, and merge with the
    saved ones.

    Articles that are already saved are identified by URL and skipped
    by the scraper entirely (no HTTP re-fetch of their bodies, no second AI
    call). The saved list is the union of freshly scraped articles and
    the saved ones, with AI fields preserved for the latter.
    """
    prefs = spec.store.load_preferences()
    retention_days = _get_retention_days(spec, prefs)
    retention_cutoff = _get_retention_cutoff(retention_days)
    existing = spec.store.load_snapshot() or {}
    existing_articles = _prune_articles(list(existing.get("articles", [])), retention_cutoff)
    known_urls = frozenset(
        a["url"]
        for a in existing_articles
        if a.get("url") and (a.get("full_text") or a.get("teaser"))
    )

    snapshot = spec.collect(known_urls=known_urls, max_age_days=retention_days)
    new_articles = list(snapshot.articles)  # scraper guarantees these are all new

    # Saved articles without any AI result (scraped without AI, or the AI call
    # failed at the time) get another chance; otherwise they'd stay "pending".
    if run_ai:
        new_urls = {article.url for article in new_articles}
        new_articles.extend(
            _article_for_ai(saved)
            for saved in existing_articles
            if saved.get("url") not in new_urls
            and not saved.get("ai_summary")
            and not saved.get("ai_categories")
        )

    if run_ai and new_articles:
        instructions = _get_effective_instructions(spec)
        categorize(new_articles, spec.system_prompt, instructions)
        # Shown at the top of the page.
        problem = take_problem()
        if problem:
            snapshot.warnings.append(problem)

    existing_by_url = {
        article["url"]: article
        for article in existing_articles
        if article.get("url")
    }
    new_articles_by_url: dict[str, dict[str, object]] = {}
    for article in new_articles:
        if not article.url:
            continue
        refreshed = article.to_dict()
        existing_article = existing_by_url.get(article.url)
        if existing_article:
            merged = dict(existing_article)
            merged.update(refreshed)
            for key in ("teaser", "full_text", "audio_url"):
                if not refreshed.get(key) and existing_article.get(key):
                    merged[key] = existing_article[key]
            for key in ("ai_categories", "ai_summary", "ai_relevance", "relevant"):
                if not refreshed.get(key) and existing_article.get(key):
                    merged[key] = existing_article[key]
            refreshed = merged
        new_articles_by_url[article.url] = refreshed
    merged_articles = list(new_articles_by_url.values())
    merged_articles.extend(
        article
        for article in existing_articles
        if article.get("url") not in new_articles_by_url
    )
    merged_articles = _prune_articles(merged_articles, retention_cutoff)
    spec.store.save_dict({
        "generated_at": snapshot.generated_at.isoformat(),
        "articles": merged_articles,
        "warnings": snapshot.warnings,
    })


def _collect_and_categorize(spec: NewsFeedSpec) -> None:
    """Read the new articles of a site and let the AI sort them."""
    _scrape_and_merge(spec, run_ai=True)


def _recategorize_saved(spec: NewsFeedSpec) -> None:
    """Re-run AI on all saved articles (e.g. after changing custom instructions)."""
    prefs = spec.store.load_preferences()
    payload = _prune_saved_articles(spec, prefs)
    if not payload:
        return
    raw_articles = payload.get("articles", [])
    if not raw_articles:
        return

    instructions = _get_effective_instructions(spec)
    articles = [_article_for_ai(article) for article in raw_articles]
    categorize(articles, spec.system_prompt, instructions)
    problem = take_problem()
    if problem:
        # Keep the former AI results instead of replacing them with nothing.
        raise RuntimeError(problem)
    payload["articles"] = [a.to_dict() for a in articles]
    spec.store.save_dict(payload)


def _get_recategorize_status(slug: str) -> dict[str, str]:
    """Return how far the renewed sorting of a site's articles is."""
    with _RECAT_STATUS_LOCK:
        status = _RECAT_STATUS.get(slug)
        if status:
            if _recategorize_status_is_stale(status):
                _RECAT_STATUS.pop(slug, None)
            else:
                return dict(status)
    return {"state": "idle", "message": "", "updated_at": ""}


def _set_recategorize_status(slug: str, state: str, message: str) -> dict[str, str]:
    """Note how far the renewed sorting is, and return the note."""
    status = {
        "state": state,
        "message": message,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    with _RECAT_STATUS_LOCK:
        _RECAT_STATUS[slug] = status
    return dict(status)


def _recategorize_status_is_stale(status: dict[str, str]) -> bool:
    """Tell whether a sorting has "run" for so long that it must have been cut off."""
    if status.get("state") != "running":
        return False
    updated_at = status.get("updated_at")
    if not updated_at:
        return True
    try:
        updated_at_dt = datetime.fromisoformat(updated_at)
    except ValueError:
        return True
    return datetime.now(UTC) - updated_at_dt > _RECAT_STATUS_STALE_AFTER


def _clear_recategorize_status(slug: str) -> None:
    """Forget the result of the last renewed sorting."""
    with _RECAT_STATUS_LOCK:
        _RECAT_STATUS.pop(slug, None)


def _run_recategorize_task(spec: NewsFeedSpec) -> None:
    """Sort all articles of a site again in the background, and note the result."""
    try:
        _recategorize_saved(spec)
    except Exception as exc:
        _set_recategorize_status(spec.slug, "error", f"Re-categorization failed: {exc}")
        return
    _set_recategorize_status(spec.slug, "success", "✓ Re-categorized")


def _filter_articles(
    articles: list[dict],
    *,
    spec: NewsFeedSpec,
    excluded: set[str],
    hidden_urls: set[str],
    category: str | None,
    retention_cutoff: datetime | None,
) -> list[dict]:
    """Apply per-feed filtering rules.

    - Articles the user closed (+ or - button) are removed.
    - Articles older than ``retention_cutoff`` are hidden from the feed.
    - ``sponsored`` relevance is always hidden.
    - Per-feed ``relevance_excludes`` map a relevance value to a category label;
      if that category is excluded, hide articles with that relevance.
    - If every AI category for an article is excluded, hide it.
    - If ``category`` filter is set, require either site_category or an AI
      category to match.
    """
    visible: list[dict] = []
    for article in articles:
        matches_selected_category = bool(
            category
            and (
                article.get("site_category") == category
                or category in set(article.get("ai_categories", []))
            )
        )
        is_hidden = article.get("url") in hidden_urls
        if category == HIDDEN_CATEGORY_KEY:
            if is_hidden:
                visible.append(article)
            continue
        if is_hidden:
            continue
        if retention_cutoff and _article_is_expired(article, retention_cutoff):
            continue
        relevance = article.get("ai_relevance", "")
        if relevance == "sponsored":
            continue
        if any(relevance == rel and label in excluded for rel, label in spec.relevance_excludes):
            continue
        ai_cats = set(article.get("ai_categories", []))
        if ai_cats and ai_cats.issubset(excluded) and not matches_selected_category:
            continue
        if category and not matches_selected_category:
            continue
        visible.append(article)
    return visible


def _normalize_published_at(value: str) -> str:
    """Return an article's date in one style. The sites write dates in different ways.

    A date in an unknown style is returned as it is.
    """
    text = value.strip()
    if not text:
        return ""

    normalized = text.replace(" | ", " ")
    has_time = ":" in normalized

    for fmt in (
        "%d.%m.%Y %H:%M",
        "%d.%m.%Y",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            parsed = datetime.strptime(normalized, fmt)
            return parsed.strftime("%Y-%m-%d %H:%M" if has_time else "%Y-%m-%d")
        except ValueError:
            continue

    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.strftime("%Y-%m-%d %H:%M" if has_time else "%Y-%m-%d")
    except ValueError:
        return text


def _parse_article_datetime(value: object) -> datetime | None:
    """Return an article's date in a form that can be compared, or None if it can't be read."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None

    normalized = text.replace(" | ", " ")
    for fmt in (
        "%d.%m.%Y %H:%M",
        "%d.%m.%Y",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            parsed = datetime.strptime(normalized, fmt)
            return parsed.replace(tzinfo=UTC)
        except ValueError:
            continue

    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _get_retention_days(spec: NewsFeedSpec, prefs: dict | None = None) -> int:
    """Return for how many days a site's articles are kept."""
    current_prefs = prefs if prefs is not None else spec.store.load_preferences()
    raw_value = current_prefs.get("retention_days", spec.max_age_days)
    try:
        return max(1, int(raw_value))
    except (TypeError, ValueError):
        return spec.max_age_days


def _get_retention_cutoff(retention_days: int) -> datetime:
    """Return the moment before which articles are too old."""
    return datetime.now(UTC) - timedelta(days=retention_days)


def _article_retention_datetime(article: dict) -> datetime | None:
    """Return when an article was published or, if unknown, when it was read."""
    published = _parse_article_datetime(article.get("published_at"))
    if published is not None:
        return published
    return _parse_article_datetime(article.get("scraped_at"))


def _article_is_expired(article: dict, retention_cutoff: datetime) -> bool:
    """Tell whether an article is too old. One without any date never is."""
    article_dt = _article_retention_datetime(article)
    return article_dt is not None and article_dt < retention_cutoff


def _prune_articles(articles: list[dict], retention_cutoff: datetime) -> list[dict]:
    """Return the articles that aren't too old."""
    return [article for article in articles if not _article_is_expired(article, retention_cutoff)]


def _prune_saved_articles(spec: NewsFeedSpec, prefs: dict | None = None) -> dict | None:
    """Return a site's saved articles, after removing those that are too old."""
    payload = spec.store.load_snapshot()
    if not payload:
        return None

    retention_cutoff = _get_retention_cutoff(_get_retention_days(spec, prefs))
    articles = list(payload.get("articles", []))
    pruned_articles = _prune_articles(articles, retention_cutoff)
    if len(pruned_articles) != len(articles):
        payload = {
            **payload,
            "articles": pruned_articles,
        }
        spec.store.save_dict(payload)
    return payload


def _split_paragraphs(text: str) -> list[str]:
    """Split an article's text into its paragraphs."""
    if not text:
        return []
    return [paragraph for paragraph in text.split("\n\n") if paragraph]


def _prepare_visible_articles(articles: list[dict]) -> list[dict]:
    """Get articles ready for the page: tidy texts and dates, newest first."""
    prepared = []
    # Newest first, whatever order the site and earlier refreshes gave.
    for article in sorted(articles, key=_article_time, reverse=True):
        # Tidying is the slowest part of building a page, so each text is tidied once.
        teaser = normalize_scraped_text(str(article.get("teaser", "")))
        full_text = normalize_scraped_text(str(article.get("full_text", "")))
        prepared.append({
            **article,
            "published_at": _normalize_published_at(str(article.get("published_at", ""))),
            "teaser": teaser,
            "full_text": full_text,
            "article_paragraphs": _split_paragraphs(full_text or teaser),
        })
    return prepared


def _article_time(article: dict) -> float:
    """Return an article's time as a number, for sorting."""
    published = _article_retention_datetime(article)
    return published.timestamp() if published else 0.0


def _pick_samples(articles: list[dict]) -> list[dict]:
    """Pick a few low-ranked articles at random for the user to check.

    The draw changes every day, not each time the page is opened. So an article
    doesn't vanish while the user thinks about it, and after a vote only that
    one is replaced.
    """
    today = datetime.now().date().isoformat()
    # Mixing the date with the address gives each article a random-looking place in the queue.
    queue = sorted(articles, key=lambda article: sha256(f"{today} {article.get('url')}".encode()).digest())
    return queue[:LOW_RANKED_SAMPLES]


def _render_feed(request: Request, spec: NewsFeedSpec, category: str | None):
    """Build the page of a news site: its filters with their counts, and the articles.

    Articles below the relevance threshold go to a separate, closed section.
    """
    prefs = spec.store.load_preferences()
    payload = _prune_saved_articles(spec, prefs) or {
        "generated_at": None,
        "articles": [],
        "warnings": ["This site has not been read yet. Choose the round arrow to read it."],
    }
    excluded = set(prefs.get("excluded_categories", []))
    hidden_urls = set(prefs.get("hidden_urls", []))
    articles = payload["articles"]
    threshold = prefs.get("relevance_threshold", 0.5)
    retention_days = _get_retention_days(spec, prefs)
    retention_cutoff = _get_retention_cutoff(retention_days)
    visible_for_counts = _filter_articles(
        articles,
        spec=spec,
        excluded=set(),
        hidden_urls=hidden_urls,
        category=None,
        retention_cutoff=retention_cutoff,
    )
    all_categories = sorted({
        cat
        for article in visible_for_counts
        for cat in article.get("ai_categories", [])
    })
    category_counts = {cat: 0 for cat in all_categories}
    for article in visible_for_counts:
        if float(article.get("relevant", 1.0)) < threshold:
            continue
        for cat in article.get("ai_categories", []):
            if cat in category_counts:
                category_counts[cat] += 1

    hidden_visible = _filter_articles(
        articles,
        spec=spec,
        excluded=excluded,
        hidden_urls=hidden_urls,
        category=HIDDEN_CATEGORY_KEY,
        retention_cutoff=retention_cutoff,
    )
    hidden_relevant_count = sum(
        1 for article in hidden_visible if float(article.get("relevant", 1.0)) >= threshold
    )

    visible = _filter_articles(
        articles,
        spec=spec,
        excluded=excluded,
        hidden_urls=hidden_urls,
        category=category,
        retention_cutoff=retention_cutoff,
    )
    visible = _prepare_visible_articles(visible)

    # Split into relevant / non-relevant using threshold
    relevant_articles = [a for a in visible if float(a.get("relevant", 1.0)) >= threshold]
    nonrelevant_articles = [a for a in visible if float(a.get("relevant", 1.0)) < threshold]
    # A few of the low-ranked ones are always shown, but not among the articles that the user closed.
    samples = _pick_samples(nonrelevant_articles) if category != HIDDEN_CATEGORY_KEY else []
    nonrelevant_articles = [a for a in nonrelevant_articles if a not in samples]

    if (
        category
        and category != HIDDEN_CATEGORY_KEY
        and category in excluded
        and category not in all_categories
    ):
        all_categories = sorted([*all_categories, category])
        category_counts[category] = sum(
            1 for article in relevant_articles
            if article.get("site_category") == category or category in article.get("ai_categories", [])
        )

    total_count = len(articles)
    hidden_count = hidden_relevant_count
    processed_count = sum(1 for a in articles if a.get("ai_categories") or a.get("ai_summary"))

    # Custom AI instructions for settings dialog
    custom_instructions = prefs.get("custom_ai_instructions")
    effective_instructions = (
        custom_instructions
        if isinstance(custom_instructions, str)
        else spec.default_custom_instructions
    )
    recategorize_status = _get_recategorize_status(spec.slug)

    return templates.TemplateResponse(
        request=request,
        name="_news_feed.html",
        context={
            "active": spec.slug,
            "feed_slug": spec.slug,
            "feed_source_name": spec.source_name,
            "feed_label": spec.label,
            "feed_source_url": spec.source_url,
            "has_audio": spec.has_audio,
            "articles": relevant_articles,
            "nonrelevant_articles": nonrelevant_articles,
            "low_ranked_samples": samples,
            "all_categories": all_categories,
            "featured_categories": [c for c in all_categories if c not in excluded],
            "other_categories": [c for c in all_categories if c in excluded],
            "category_counts": category_counts,
            "excluded_categories": excluded,
            "selected_category": category,
            "hidden_category_key": HIDDEN_CATEGORY_KEY,
            "hidden_category_label": HIDDEN_CATEGORY_LABEL,
            "hidden_count": hidden_count,
            "hidden_urls": hidden_urls,
            "votes": spec.store.load_votes(),
            "learned": _last_learned(spec),
            "custom_instructions": effective_instructions,
            "relevance_threshold": threshold,
            "retention_days": retention_days,
            "warnings":payload.get("warnings", []),
            "generated_at": format_local_timestamp(payload.get("generated_at")),
            "total_count": total_count,
            "processed_count": processed_count,
            "unprocessed_count": total_count - processed_count,
            "recategorize_status": recategorize_status,
        },
    )


def _register_news_routes(spec: NewsFeedSpec) -> None:
    """Set up the page of one news site and everything its buttons need."""
    slug = spec.slug

    @app.get(f"/{slug}", name=f"{slug}_index")
    def _index(
        request: Request,
        category: str | None = Query(default=None),
    ):
        """The page of the site. If the site was never read, that happens first."""
        if spec.store.load_snapshot() is None:
            _collect_and_categorize(spec)
        return _render_feed(request, spec, category)

    @app.post(f"/{slug}/categories/star", name=f"{slug}_categories_star")
    async def _star(request: Request) -> JSONResponse:
        """Star a category or remove its star. Articles that have only categories without a star are hidden."""
        body = await request.json()
        cat = body.get("category")
        if not cat:
            return JSONResponse({"error": "missing category"}, status_code=400)
        with _PREFERENCES_LOCK:
            prefs = spec.store.load_preferences()
            excluded = set(prefs.get("excluded_categories", []))
            if cat in excluded:
                excluded.discard(cat)
                starred = True
            else:
                excluded.add(cat)
                starred = False
            prefs["excluded_categories"] = sorted(excluded)
            spec.store.save_preferences(prefs)
        return JSONResponse({"category": cat, "starred": starred})

    @app.post(f"/{slug}/vote", name=f"{slug}_vote")
    def _vote(body: dict = Body()) -> JSONResponse:
        """Close one article and remember whether the user wants more (+) or less (-) like it."""
        url, vote = body.get("url"), body.get("vote")
        if not url or vote not in (1, -1):
            return JSONResponse({"error": "The vote was incomplete. Reload the page and try again."}, status_code=400)
        spec.store.save_vote(url, vote)
        with _PREFERENCES_LOCK:
            prefs = spec.store.load_preferences()
            hidden = set(prefs.get("hidden_urls", []))
            hidden.add(url)
            prefs["hidden_urls"] = sorted(hidden)
            spec.store.save_preferences(prefs)
        return JSONResponse({"url": url, "vote": vote, "hidden": True})

    @app.post(f"/{slug}/unhide", name=f"{slug}_unhide")
    async def _unhide(request: Request) -> JSONResponse:
        """Show a closed article again and forget its vote."""
        body = await request.json()
        url = body.get("url")
        if not url:
            return JSONResponse({"error": "missing url"}, status_code=400)
        with _PREFERENCES_LOCK:
            prefs = spec.store.load_preferences()
            hidden = set(prefs.get("hidden_urls", []))
            hidden.discard(url)
            prefs["hidden_urls"] = sorted(hidden)
            spec.store.save_preferences(prefs)
        spec.store.remove_vote(url)
        return JSONResponse({"url": url, "hidden": False})

    @app.get(f"/{slug}/settings", name=f"{slug}_settings")
    def _settings_get() -> JSONResponse:
        """The site's settings."""
        prefs = spec.store.load_preferences()
        override = prefs.get("custom_ai_instructions")
        return JSONResponse({
            "custom_ai_instructions": override if isinstance(override, str) else None,
            "default_instructions": spec.default_custom_instructions,
            "relevance_threshold": prefs.get("relevance_threshold", 0.5),
            "retention_days": _get_retention_days(spec, prefs),
        })

    @app.get(f"/{slug}/recategorize-status", name=f"{slug}_recategorize_status")
    def _recategorize_status_get() -> JSONResponse:
        """How far the renewed sorting is. The page asks repeatedly while it runs."""
        return JSONResponse(_get_recategorize_status(spec.slug))

    @app.get(f"/api/{slug}/feed-meta", name=f"{slug}_feed_meta")
    def _feed_meta() -> JSONResponse:
        """The number of articles and the time of the last refresh, to update the page's header."""
        payload = spec.store.load_snapshot() or {}
        articles = payload.get("articles", [])
        total = len(articles)
        processed = sum(1 for a in articles if a.get("ai_categories") or a.get("ai_summary"))
        return JSONResponse({
            "generated_at": format_local_timestamp(payload.get("generated_at")),
            "total_count": total,
            "processed_count": processed,
            "unprocessed_count": total - processed,
        })

    @app.post(f"/{slug}/settings", name=f"{slug}_settings_post")
    async def _settings_post(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
        """Save the site's settings and, if asked, sort its articles again in the background."""
        body = await request.json()
        instructions = body.get("custom_ai_instructions")
        recategorize = body.get("recategorize", False)

        with _PREFERENCES_LOCK:
            prefs = spec.store.load_preferences()
            # The page leaves the text out if the user didn't change it. Otherwise a page that
            # was opened before the night would undo what the AI learned since then.
            if "custom_ai_instructions" not in body:
                pass
            elif instructions is None or instructions == "":
                prefs["custom_ai_instructions"] = None
            else:
                prefs["custom_ai_instructions"] = str(instructions)[:MAX_PROFILE_LENGTH]

            raw_threshold = body.get("relevance_threshold")
            if raw_threshold is not None:
                try:
                    prefs["relevance_threshold"] = max(0.0, min(1.0, float(raw_threshold)))
                except (TypeError, ValueError):
                    pass

            raw_retention = body.get("retention_days")
            if raw_retention is not None:
                try:
                    prefs["retention_days"] = max(1, int(raw_retention))
                except (TypeError, ValueError):
                    pass

            spec.store.save_preferences(prefs)
        _prune_saved_articles(spec, prefs)

        started = False
        if recategorize:
            status = _get_recategorize_status(spec.slug)
            if status["state"] != "running":
                status = _set_recategorize_status(spec.slug, "running", "⏳ Re-categorizing…")
                background_tasks.add_task(_run_recategorize_task, spec)
                started = True
        else:
            _clear_recategorize_status(spec.slug)
            status = _get_recategorize_status(spec.slug)

        return JSONResponse({
            "ok": True,
            "recategorize": recategorize,
            "recategorize_started": started,
            "recategorize_status": status,
        })


for _spec in NEWS_FEEDS:
    _register_news_routes(_spec)
del _spec

# Add-ons with pages of their own add them here.
for _add_on in ADD_ONS:
    if hasattr(_add_on, "register"):
        _add_on.register(app, templates)


# An add-on may already use the address "/". Then that one wins.
@app.get("/")
@app.get("/start")
def start_page() -> RedirectResponse:
    """Go to the first site that isn't switched off. World opens the news with this address."""
    groups = tab_groups(load_global_settings().get("disabled_feeds", []))
    return RedirectResponse(groups[0][1][0].path if groups else "/log")


# ── Refresh everything ───────────────────────────────────────────────

def _refresh_news(spec: NewsFeedSpec, *, learn: bool = False) -> str:
    """Read and sort the new articles of one site.

    With ``learn``, the AI first adjusts the interests to the user's votes, so
    that the new articles are already sorted by them.
    """
    learned = ""
    if learn:
        try:
            learned = _learn_from_votes(spec)
        except Exception as exc:  # the news matters more than the votes, which stay saved
            logger.warning("Learning from votes for %s failed: %s", spec.slug, exc)
            learned = "learning from your votes failed and will be tried again next night"
    _collect_and_categorize(spec)
    payload = spec.store.load_snapshot() or {}
    return f"ok – {len(payload.get('articles', []))} articles" + (f", {learned}" if learned else "")


def _run_refresh(scope: str, jobs: dict[str, Callable[[], str]]) -> JSONResponse:
    """Carry out refreshes one after another and write the result to the log.

    A site that fails doesn't stop the others. Only one refresh runs at a time,
    because two would read the same sites and pay the AI twice. The pages follow
    the progress through /refresh-status.
    """
    started_at = datetime.now(UTC)
    with _REFRESH_STATE_LOCK:
        if _REFRESH_STATE["running"]:
            return JSONResponse({"error": "A refresh is already running"}, status_code=409)
        _REFRESH_STATE["running"] = True
        _REFRESH_STATE["started_at"] = started_at.isoformat()

    get_and_reset_usage()  # count the AI's tokens from zero
    feeds: dict[str, str] = {}
    try:
        for name, job in jobs.items():
            try:
                feeds[name] = job()
            except Exception as exc:
                feeds[name] = f"error – {exc}"
    finally:
        completed_at = datetime.now(UTC)
        result = {
            "started_at": started_at.isoformat(),
            "completed_at": completed_at.isoformat(),
            "status": "ok" if all(text.startswith("ok") for text in feeds.values()) else "partial_failure",
            "duration_seconds": round((completed_at - started_at).total_seconds()),
            "feeds": feeds,
            "ai_usage": get_and_reset_usage(),
            "scope": scope,
        }
        with _REFRESH_STATE_LOCK:
            _REFRESH_STATE["running"] = False
        _remember_last_refresh(result)
        _append_refresh_log(result)

    return JSONResponse({"status": result["status"], "refreshed_at": result["completed_at"], "feeds": feeds})


@app.get("/refresh-all")
def refresh_all() -> JSONResponse:
    """Refresh all sites that aren't switched off, and learn from the votes. World calls this at night."""
    disabled = load_global_settings().get("disabled_feeds", [])
    jobs: dict[str, Callable[[], str]] = {
        spec.slug: partial(_refresh_news, spec, learn=True) for spec in NEWS_FEEDS if spec.slug not in disabled
    }
    # Pages of another kind come last: they can take long, and the news shouldn't wait for them.
    jobs.update({page.log_name: page.refresh for page in EXTRA_PAGES if page.slug not in disabled})
    return _run_refresh("all", jobs)


@app.get("/api/refresh-feed/{feed_key}")
def refresh_single_feed(feed_key: str) -> JSONResponse:
    """Refresh one site: the round arrow next to its name."""
    for page in EXTRA_PAGES:
        if page.slug == feed_key:
            return _run_refresh(feed_key, {page.log_name: page.refresh})
    spec = find_spec(feed_key)
    if spec is None:
        return JSONResponse({"error": f"Unknown feed: {feed_key}"}, status_code=404)
    return _run_refresh(feed_key, {feed_key: partial(_refresh_news, spec)})


@app.get("/refresh-status")
def refresh_status() -> JSONResponse:
    """Whether a refresh is running, and how the last one ended."""
    with _REFRESH_STATE_LOCK:
        state = dict(_REFRESH_STATE)
    # World asks this before it restarts the server, so that no work is cut off.
    state["busy"] = bool(state.get("running")) or any(
        _get_recategorize_status(spec.slug)["state"] == "running" for spec in NEWS_FEEDS
    )
    # The AI's libraries take much memory. World restarts the server to free it.
    state["ai_loaded"] = any(service.key in sys.modules for service in SERVICES.values())
    return JSONResponse(state)


@app.get("/api/refresh-log")
def api_refresh_log() -> JSONResponse:
    """The results of the last refreshes, newest first."""
    return JSONResponse(list(reversed(_REFRESH_LOG)))


def _service_choices(services: dict[str, Service]) -> list[dict[str, str | bool]]:
    """Describe the AI services of one job for a list to choose from."""
    return [
        {
            "key": s.key, "label": f"{s.label} ({s.company})", "model": remembered_model(s),
            "company": s.company, "key_saved": key_is_saved(APP, s.key),
        }
        for s in services.values()
    ]


@app.get("/api/global-settings")
def api_get_global_settings() -> JSONResponse:
    """The settings that apply to all sites, for their settings window."""
    settings = load_global_settings()
    return JSONResponse({
        "ai_service": chosen_service().key,
        "ai_services": _service_choices(SERVICES),
        "learning_service": chosen_learning_service().key,
        "learning_services": _service_choices(LEARNING_SERVICES),
        "disabled_feeds": settings.get("disabled_feeds", []),
    })


@app.post("/api/global-settings")
async def api_post_global_settings(request: Request) -> JSONResponse:
    """Save the settings that apply to all sites."""
    body = await request.json()
    settings = load_global_settings()
    if body.get("ai_service") in SERVICES:
        settings["ai_service"] = body["ai_service"]
    if body.get("learning_service") in LEARNING_SERVICES:
        settings["learning_service"] = body["learning_service"]
    disabled = body.get("disabled_feeds")
    if isinstance(disabled, list):
        settings["disabled_feeds"] = [f for f in disabled if isinstance(f, str)]
    save_global_settings(settings)
    return JSONResponse({"ok": True})


@app.get("/log")
def log_page(request: Request):
    """The log: when the sites were refreshed, what was found, what failed and what the AI used."""
    _SEP = " \u2013 "  # " – "
    raw = list(reversed(_REFRESH_LOG))
    entries = []
    for e in raw:
        feeds = e.get("feeds", {})
        error_feeds = [
            {"slug": slug, "detail": result.split(_SEP, 1)[1] if _SEP in result else result}
            for slug, result in feeds.items()
            if result.startswith("error")
        ]
        ok_feeds = []
        for slug, result in feeds.items():
            if result.startswith("ok"):
                detail = result.split(_SEP, 1)[1] if _SEP in result else ""
                # Strip redundant unit words for compact display
                for word in ("articles", "article", "topics", "topic", "posts", "post", "items", "item"):
                    detail = detail.replace(f" {word}", "").strip()
                ok_feeds.append({"slug": slug, "detail": detail})
        dur = e.get("duration_seconds") or 0
        scope = e.get("scope", "all")
        scope_label = "All feeds"
        if scope != "all":
            # Look up the display name. A site that was removed since then has none.
            scope_label = next((site.label for site in (*NEWS_FEEDS, *EXTRA_PAGES) if site.slug == scope), scope)
        entries.append({
            **e,
            "started_at_local": format_local_timestamp(e.get("started_at", "")),
            "duration_mins": int(dur) // 60,
            "duration_secs": int(dur) % 60,
            "error_feeds": error_feeds,
            "ok_feeds": ok_feeds,
            "scope_label": scope_label,
        })
    # Pass current refresh state so the template can show an in-progress card
    with _REFRESH_STATE_LOCK:
        is_running = _REFRESH_STATE["running"]
        running_since = format_local_timestamp(_REFRESH_STATE["started_at"] or "") if is_running else ""
    return templates.TemplateResponse(
        request=request,
        name="log.html",
        context={
            "active": "log",
            "entries": entries,
            "is_running": is_running,
            "running_since": running_since,
        },
    )


def _exit_with_owner() -> None:
    """End the server when the app that started it closes our input line.

    That also happens if the app crashes, so no server is left behind.
    """
    try:
        sys.stdin.buffer.read()
    finally:
        os._exit(0)


def main() -> None:
    """Start the server. It can be reached only from this PC."""
    # The World app picks a free port and owns the server; by hand it is 8000.
    if os.environ.get("MY_NEWS_FEED_OWNED"):
        Thread(target=_exit_with_owner, daemon=True).start()
    port = int(os.environ.get("MY_NEWS_FEED_PORT", "8000"))
    uvicorn.run("news_feed.main:app", host="127.0.0.1", port=port, reload=False)


if __name__ == "__main__":
    main()
