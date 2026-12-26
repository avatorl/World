"""Generic article categorizer that uses the AI service chosen in the settings.

Each source supplies only its system prompt; the batching, API call, and JSON parsing
logic is shared here.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from threading import Lock

from news_feed.ai_model import (
    Service,
    chosen_learning_service,
    chosen_service,
    latest_model,
    make_client,
    remembered_model,
    version_of,
)
from news_feed.ai_prompts import LEARN_INTERESTS_PROMPT
from news_feed.models import NewsArticle

logger = logging.getLogger(__name__)

MAX_ARTICLE_TEXT_LENGTH = 800
MAX_BATCH_SIZE = 10
# Room for ten summaries plus the thinking that the model does before it answers.
MAX_OUTPUT_TOKENS = 16000
# Haiku costs five times as much for requests over 100,000 tokens, so none may
# get there. A token is at least one byte long, so a text of this many bytes
# can't have more tokens than that, in any language. The rest is a reserve for
# what the service adds itself, such as the description of the answer's shape.
MAX_REQUEST_BYTES = 90_000

# The shape of the answer. The service makes the model keep to it, so it can
# always be read as JSON.
_ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "articles": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "ai_categories": {"type": "array", "items": {"type": "string"}},
                    "ai_summary": {"type": "string"},
                    "ai_relevance": {"type": "string"},
                    "relevant": {"type": "number"},
                },
                "required": ["index", "ai_categories", "ai_summary", "ai_relevance", "relevant"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["articles"],
    "additionalProperties": False,
}

# The shape of the answer when the AI updates the reader's interests.
_PROFILE_SCHEMA = {
    "type": "object",
    "properties": {"changes": {"type": "string"}, "profile": {"type": "string"}},
    "required": ["changes", "profile"],
    "additionalProperties": False,
}
# The longest description of the interests that is saved and sent with the articles.
MAX_PROFILE_LENGTH = 4000


class AiUnavailable(Exception):
    """The AI can't be used at all right now. The message is for the user."""


_problem_lock = Lock()
_problem = ""


def _set_problem(text: str) -> None:
    """Remember why the AI failed, to show it on the page."""
    global _problem
    logger.error("%s", text)
    with _problem_lock:
        _problem = text


def take_problem() -> str:
    """Return why the last AI run failed, or "", and forget it."""
    global _problem
    with _problem_lock:
        text, _problem = _problem, ""
    return text


def _ask(service: Service, client, system: str, text: str, schema: dict | None = None) -> str:
    """Send one request to the newest model and return its text.

    Raises AiUnavailable if further requests would fail the same way.
    """
    # WARNING: a larger request would cost much more, so it is never sent. A
    # group of articles is then halved and tried again by the caller.
    size = len((system + text).encode("utf-8", "replace"))
    if size > MAX_REQUEST_BYTES:
        raise ValueError(f"the request is too large ({size} bytes, the limit is {MAX_REQUEST_BYTES})")
    # Both libraries name their errors alike.
    errors = service.library
    try:
        model = latest_model(service, client)
        send = _ask_anthropic if service.key == "anthropic" else _ask_openai
        return send(service, client, model, system, text, schema)
    except errors.AuthenticationError as exc:
        raise AiUnavailable(f"{service.company} refused the saved key. Save a valid one; the README says how.") from exc
    except errors.PermissionDeniedError as exc:
        raise AiUnavailable(
            f"The {service.company} key lacks a permission. It must be allowed to list the models and to use {service.label}."
        ) from exc
    except errors.RateLimitError as exc:
        raise AiUnavailable(f"The usage limit or credit at {service.company} is used up. Check the account, or refresh again later.") from exc
    except errors.APIConnectionError as exc:
        raise AiUnavailable(f"{service.company} could not be reached. Check the internet connection and refresh again.") from exc
    except errors.BadRequestError as exc:
        if "credit balance" in str(exc):
            raise AiUnavailable(f"The {service.company} account has no credit left. Add some under Billing on its website.") from exc
        raise
    except RuntimeError as exc:  # no model of this family
        raise AiUnavailable(str(exc)) from exc


def _ask_anthropic(service: Service, client, model: str, system: str, text: str, schema: dict | None) -> str:
    """Send one request to Claude and return its text.

    An answer that was cut off counts as a failure, because it can't be trusted.
    """
    options: dict = {}
    # Models before version 5 don't all know the effort setting.
    if (version_of(service, model) or (0, 0))[0] >= 5:
        options["effort"] = service.effort
    if schema:
        options["format"] = {"type": "json_schema", "schema": schema}
    response = client.messages.create(
        model=model,
        max_tokens=MAX_OUTPUT_TOKENS,
        system=system,
        messages=[{"role": "user", "content": text}],
        **({"output_config": options} if options else {}),
    )
    usage = response.usage
    _track_usage(
        model,
        usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0),
        usage.output_tokens,
    )
    if response.stop_reason != "end_turn":
        raise ValueError(f"the answer is incomplete ({response.stop_reason})")
    return "".join(block.text for block in response.content if block.type == "text").strip()


def _ask_openai(service: Service, client, model: str, system: str, text: str, schema: dict | None) -> str:
    """Send one request to OpenAI and return its text, with the same rules as for Claude."""
    options: dict = {}
    if schema:
        options["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "answer", "strict": True, "schema": schema},
        }
    response = client.chat.completions.create(
        model=model,
        reasoning_effort=service.effort,
        max_completion_tokens=MAX_OUTPUT_TOKENS,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": text}],
        **options,
    )
    if response.usage:
        _track_usage(model, response.usage.prompt_tokens, response.usage.completion_tokens)
    choice = response.choices[0]
    if choice.finish_reason != "stop" or choice.message.refusal:
        raise ValueError(f"the answer is incomplete ({choice.finish_reason})")
    return (choice.message.content or "").strip()


# ── Token usage tracking ────────────────────────────────────────────
_usage_lock = Lock()
_usage_totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "api_calls": 0}
_models_used: list[str] = []


def _track_usage(model: str, read: int, written: int) -> None:
    """Add the size of one request and its answer to the totals."""
    with _usage_lock:
        _usage_totals["prompt_tokens"] += read
        _usage_totals["completion_tokens"] += written
        _usage_totals["total_tokens"] += read + written
        _usage_totals["api_calls"] += 1
        if model not in _models_used:
            _models_used.append(model)


def get_and_reset_usage() -> dict[str, int]:
    """Return accumulated token usage since last reset, then zero counters."""
    with _usage_lock:
        snapshot = dict(_usage_totals)
        _usage_totals["prompt_tokens"] = 0
        _usage_totals["completion_tokens"] = 0
        _usage_totals["total_tokens"] = 0
        _usage_totals["api_calls"] = 0
        snapshot["model"] = " + ".join(_models_used) or remembered_model()
        _models_used.clear()
    return snapshot


def categorize(
    articles: list[NewsArticle],
    system_prompt: str,
    custom_instructions: str = "",
) -> list[NewsArticle]:
    """Enrich ``articles`` in-place with ai_categories/ai_summary/ai_relevance/relevant.

    Never raises. If the AI can't be used (no key, no connection...), the
    articles stay as they are and ``take_problem`` says why.
    """
    if not articles:
        return articles

    service = chosen_service()
    try:
        client = make_client(service)
    except RuntimeError as exc:
        _set_problem(f"Articles were not sorted by AI. {exc}")
        return articles

    effective_prompt = system_prompt
    if custom_instructions:
        effective_prompt += (
            "\n\n--- Additional relevance policy (do NOT change the JSON schema) ---\n"
            "Use the following interest profile to determine the 'relevant' score "
            "(0.0 = not relevant at all, 1.0 = highly relevant):\n"
            + custom_instructions[:MAX_PROFILE_LENGTH]
        )

    try:
        for batch_start in range(0, len(articles), MAX_BATCH_SIZE):
            batch = articles[batch_start : batch_start + MAX_BATCH_SIZE]
            _categorize_batch_with_fallback(service, client, batch, effective_prompt, offset=batch_start)
    except AiUnavailable as exc:
        # Every further batch would fail too, so stop here.
        _set_problem(f"Not all articles were sorted by AI. {exc}")

    return articles


def _categorize_batch_with_fallback(
    service: Service,
    client,
    batch: list[NewsArticle],
    system_prompt: str,
    *,
    offset: int,
) -> None:
    """Sort a group of articles. If that fails, try again with each half.

    This way one article that the AI can't handle doesn't spoil the others.
    """
    if not batch:
        return

    if _categorize_batch(service, client, batch, system_prompt, offset=offset):
        return

    if len(batch) == 1:
        logger.warning("AI categorization failed for article at offset %d", offset)
        return

    midpoint = len(batch) // 2
    _categorize_batch_with_fallback(
        service,
        client,
        batch[:midpoint],
        system_prompt,
        offset=offset,
    )
    _categorize_batch_with_fallback(
        service,
        client,
        batch[midpoint:],
        system_prompt,
        offset=offset + midpoint,
    )


def _categorize_batch(
    service: Service,
    client,
    batch: list[NewsArticle],
    system_prompt: str,
    *,
    offset: int,
) -> bool:
    """Send one group of articles to the AI and fill in its answers.

    Returns False if the answer couldn't be used.
    """
    user_parts: list[str] = []
    for i, article in enumerate(batch):
        body_snippet = (
            article.full_text[:MAX_ARTICLE_TEXT_LENGTH]
            if article.full_text
            else article.teaser[:MAX_ARTICLE_TEXT_LENGTH]
        )
        user_parts.append(
            f"--- Article {i} ---\n"
            f"Title: {article.title[:300]}\n"
            f"Site category: {article.site_category[:100]}\n"
            f"Text: {body_snippet}\n"
        )

    user_message = "\n".join(user_parts)
    raw_output = ""

    try:
        raw_output = _ask(service, client, system_prompt, user_message, _ANSWER_SCHEMA)
        parsed = json.loads(raw_output)["articles"]

        for entry in parsed:
            idx = entry.get("index")
            if not isinstance(idx, int) or idx < 0 or idx >= len(batch):
                continue
            article = batch[idx]
            article.ai_categories = entry.get("ai_categories", []) or []
            article.ai_summary = entry.get("ai_summary", "") or ""
            article.ai_relevance = entry.get("ai_relevance", "other") or "other"
            raw_relevant = entry.get("relevant", 1.0)
            try:
                article.relevant = max(0.0, min(1.0, float(raw_relevant)))
            except (TypeError, ValueError):
                article.relevant = 1.0

        logger.info(
            "AI batch at offset %d: categorized %d/%d articles",
            offset, len(parsed), len(batch),
        )
        return True

    except json.JSONDecodeError as exc:
        logger.warning(
            "Failed to parse the AI's answer as JSON: %s\nRaw: %s",
            exc, raw_output[:300],
        )
        return False
    except AiUnavailable:
        raise
    except Exception as exc:  # a problem with this batch only
        logger.warning("AI categorization failed for batch at offset %d: %s", offset, exc)
        return False


def learn_interests(
    site: str,
    votes: list[dict],
    threshold: float,
    load: Callable[[], str],
    save: Callable[[str, str, str, list[dict]], bool],
) -> int:
    """Let the AI update the description of the interests from the user's + and - votes.

    The votes are sent in groups of ten, and each group builds on the text that
    the one before led to. ``load`` returns the current text. ``save`` gets the
    text that was sent, the new one, what was changed and the votes; it returns
    False if the user changed the text meanwhile. Votes of a group that fails
    stay new, so they are tried again next time.

    Returns how many votes were used. Raises AiUnavailable if the AI can't be used.
    """
    if not votes:
        return 0
    service = chosen_learning_service()
    try:
        client = make_client(service)
    except RuntimeError as exc:
        raise AiUnavailable(str(exc)) from exc

    used = 0
    for start in range(0, len(votes), MAX_BATCH_SIZE):
        group = votes[start : start + MAX_BATCH_SIZE]
        profile = load()
        text = (
            f"Site: {site}\nLimit: {threshold:.2f}\n\n"
            f"<current_profile>\n{profile}\n</current_profile>\n\n<votes>\n"
            + "\n".join(_describe_vote(vote) for vote in group)
            + "\n</votes>"
        )
        try:
            answer = json.loads(_ask(service, client, LEARN_INTERESTS_PROMPT, text, _PROFILE_SCHEMA))
            learned = answer["profile"].strip()
            # A text that is empty or would be cut off must not replace the user's own.
            if not learned or len(learned) > MAX_PROFILE_LENGTH:
                raise ValueError(f"the new description has {len(learned)} characters")
            # Only other spaces or line breaks: nothing was changed.
            if learned.split() == profile.split():
                learned = profile
            if save(profile, learned, answer["changes"].strip(), group):
                used += len(group)
        except AiUnavailable:
            raise
        except Exception as exc:  # a problem with this group only
            logger.warning("Learning from votes for %s failed at %d: %s", site, start, exc)
    return used


def _describe_vote(vote: dict) -> str:
    """Describe one voted article to the AI in a few lines."""
    score = vote.get("relevant")
    return (
        f"--- Vote: {'+' if vote['vote'] > 0 else '-'} | Score: {'unknown' if score is None else format(score, '.2f')} ---\n"
        f"Title: {(vote.get('title') or '')[:300]}\n"
        f"Site category: {(vote.get('site_category') or '')[:100]}\n"
        f"Tags: {', '.join(vote.get('ai_categories') or [])[:200]}\n"
        f"Summary: {(vote.get('summary') or '')[:500]}\n"
    )
