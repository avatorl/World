"""Shared web client for all sites.

It says openly that it is a news reader, waits a little after each page, and
tries again later if a site is busy (answers 429 and 503), as long as the site asks.
"""

from __future__ import annotations

import random
import time
from typing import Any

import httpx

from news_feed.config import REQUEST_DELAY_SECONDS, REQUEST_TIMEOUT_SECONDS

# Sent with every request, so that a site knows what is reading it.
_HEADERS: dict[str, str] = {
    "User-Agent": "World-news-reader/1.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def _try_http2() -> bool:
    """Enable HTTP/2 only if the ``h2`` package is available."""
    try:
        import h2  # noqa: F401
    except ImportError:
        return False
    return True


def make_client(site: str, language: str = "en-US,en;q=0.9") -> httpx.Client:
    """Return a connection for reading one site. ``language`` is the language asked for."""
    return httpx.Client(
        headers={**_HEADERS, "Accept-Language": language},
        timeout=REQUEST_TIMEOUT_SECONDS,
        follow_redirects=True,
        http2=_try_http2(),
    )


def _jitter_sleep(base: float = REQUEST_DELAY_SECONDS) -> None:
    """Sleep ``base`` seconds ±40% of jitter, never below 0."""
    if base <= 0:
        return
    jitter = random.uniform(-0.4, 0.4) * base
    time.sleep(max(0.0, base + jitter))


def polite_get(
    client: httpx.Client,
    url: str,
    *,
    referer: str | None = None,
    max_retries: int = 3,
    delay_after: bool = True,
    **kwargs: Any,
) -> httpx.Response:
    """GET ``url`` with jitter + 429/503 retry.

    After a successful response we sleep (jittered) before returning,
    so the caller doesn't need its own ``time.sleep``. Set
    ``delay_after=False`` to skip it (e.g. for the last request in a
    batch).

    Also retries on transport-level connection failures (RemoteProtocolError,
    ReadError, ConnectError) — these include HTTP/2 GOAWAY frames sent by the
    server when it closes a long-lived connection. The httpx connection pool
    will automatically open a fresh connection on the next attempt.
    """
    extra_headers = dict(kwargs.pop("headers", {}) or {})
    if referer:
        extra_headers["Referer"] = referer

    attempt = 0
    while True:
        attempt += 1
        try:
            response = client.get(url, headers=extra_headers or None, **kwargs)
        except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError) as exc:
            if attempt >= max_retries:
                raise
            # Brief back-off before retrying on a fresh connection.
            time.sleep(min(2.0 ** (attempt - 1), 8.0) + random.uniform(0, 1.0))
            continue

        if response.status_code not in (429, 503) or attempt >= max_retries:
            if delay_after:
                _jitter_sleep()
            return response

        # Honour Retry-After if present; otherwise exponential backoff.
        retry_after = response.headers.get("Retry-After")
        wait: float
        if retry_after and retry_after.isdigit():
            wait = min(float(retry_after), 30.0)
        else:
            wait = min(2.0 ** attempt, 15.0)
        time.sleep(wait + random.uniform(0, 0.5))
