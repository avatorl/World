"""Which AI services do the work, their keys, and their newest models.

There are two jobs. A small, cheap model sorts the news and sums it up. A
stronger one learns the user's interests from the votes: that is little text,
but it decides how all later articles are sorted. The service for each job is
chosen in the page's Global Settings. No model name is written
in the code: the newest model of the family is picked from the list that the
service offers to the key.

"The AI" in my-news-feed/README.md says how to save a key.
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import anthropic
    import openai

from news_feed.database import load_document
from news_feed.read_encrypted_key import read_key

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Service:
    """One AI service for one job. ``key`` is also the name of its encrypted key file."""

    key: str
    company: str
    label: str          # shown in the settings
    pattern: str        # model names, with "major" and "minor" version
    effort: str         # how much the model thinks: sorting news needs little
    memory: str         # name of the file that remembers the newest model
    timeout: float = 120.0  # seconds to wait for an answer

    @property
    def library(self) -> ModuleType:
        """The service's Python library, which is named like its key.

        Loading it takes seconds, so it waits until the AI is really used.
        Otherwise opening the news would be slow for nothing.
        """
        return import_module(self.key)


# ── Settings ─────────────────────────────────────────────────────────
# For sorting the news.
SERVICES = {
    "anthropic": Service(
        "anthropic", "Anthropic", "Claude Haiku",
        r"^claude-haiku-(?P<major>\d{1,2})(?:-(?P<minor>\d{1,2}))?(?:-\d{8})?$", "low", "latest-anthropic",
    ),
    "openai": Service(
        "openai", "OpenAI", "GPT Luna",
        r"^gpt-(?P<major>\d+)(?:\.(?P<minor>\d+))?-luna(?:-\d{4}-\d{2}-\d{2})?$", "low", "latest-openai",
    ),
}
# For learning the interests from the votes. These models are stronger and think longer.
LEARNING_SERVICES = {
    "anthropic": Service(
        "anthropic", "Anthropic", "Claude Sonnet",
        r"^claude-sonnet-(?P<major>\d{1,2})(?:-(?P<minor>\d{1,2}))?(?:-\d{8})?$", "medium", "latest-anthropic-learning", 300.0,
    ),
    "openai": Service(
        "openai", "OpenAI", "GPT Sol",
        r"^gpt-(?P<major>\d+)(?:\.(?P<minor>\d+))?-sol(?:-\d{4}-\d{2}-\d{2})?$", "medium", "latest-openai-learning", 300.0,
    ),
}
DEFAULT_SERVICE = "anthropic"
APP = "world-news-feed"
REMEMBER_SECONDS = 24 * 60 * 60


def chosen_service() -> Service:
    """Return the service chosen for sorting the news, or the default one."""
    return _chosen("ai_service", SERVICES)


def chosen_learning_service() -> Service:
    """Return the service chosen for learning the interests, or the default one."""
    return _chosen("learning_service", LEARNING_SERVICES)


def _chosen(setting: str, services: dict[str, Service]) -> Service:
    """Look up a choice in the global settings."""
    try:
        return services[load_document("settings/global")[setting]]
    except (KeyError, TypeError):  # nothing chosen yet
        return services[DEFAULT_SERVICE]


def make_client(service: Service) -> anthropic.Anthropic | openai.OpenAI:
    """Open the encrypted key and return a client that uses it.

    Raises RuntimeError with a plain explanation if there is no usable key.
    The key goes straight to the client and is never logged.
    """
    key = read_key(APP, service.key)
    if service.key == "anthropic":
        return service.library.Anthropic(api_key=key, timeout=service.timeout)
    return service.library.OpenAI(api_key=key, timeout=service.timeout)


def version_of(service: Service, name: str) -> tuple[int, int] | None:
    """Return the version in a model name, such as (5, 5), or None."""
    match = re.match(service.pattern, name)
    return (int(match["major"]), int(match["minor"] or 0)) if match else None


def pick_latest(service: Service, names: list[str]) -> str:
    """Return the newest model of the service's family in a list of names.

    Versions are compared as numbers, so 5.10 is newer than 5.9. If a version
    is listed with and without a release date, the shorter name wins.
    """
    found = [name for name in names if version_of(service, name)]
    if not found:
        raise RuntimeError(f"{service.company} lists no {service.label} model for this key.")
    return max(found, key=lambda name: (version_of(service, name), -len(name)))


def _memory_file(service: Service) -> Path:
    """The small file that remembers the newest model of a service."""
    return Path(os.environ["LOCALAPPDATA"]) / APP / f"{service.memory}.txt"


def remembered_model(service: Service | None = None) -> str:
    """Return the last answer, however old, or "" if there is none."""
    service = service or chosen_service()
    try:
        name = _memory_file(service).read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return name if version_of(service, name) else ""


def latest_model(service: Service, client: anthropic.Anthropic | openai.OpenAI) -> str:
    """Return the newest model. Asks the service (free) at most once a day."""
    name = remembered_model(service)
    path = _memory_file(service)
    try:
        if name and time.time() - path.stat().st_mtime < REMEMBER_SECONDS:
            return name
    except OSError:
        pass
    name = pick_latest(service, [model.id for model in client.models.list()])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    except OSError as exc:
        # The answer is still good; the list is simply requested again next time.
        logger.info("The model name could not be remembered: %s", exc)
    return name
