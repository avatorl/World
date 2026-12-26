"""Tidies the text taken from web pages: extra spaces, line breaks and repeated paragraphs."""
from __future__ import annotations

import re
from datetime import datetime

_BLOCK_BREAK_RE = re.compile(r"\n\s*\n+")
_INLINE_BREAK_RE = re.compile(r"\s*\n\s*")
_MULTISPACE_RE = re.compile(r"[ \t\f\v]+")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?%)\]}\u201d\u00bb])")
_SPACE_AFTER_OPEN_RE = re.compile(r"([(\[{\u201e\u00ab])\s+")
_TAB_BREAK_RE = re.compile(r"\t+\s*")


def normalize_scraped_text(text: str) -> str:
    """Collapse scraper noise while preserving real paragraph breaks."""
    if not text:
        return ""

    normalized = (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\u2028", "\n")
        .replace("\xa0", " ")
        .strip()
    )
    if not normalized:
        return ""

    normalized = _TAB_BREAK_RE.sub("\n\n", normalized)

    paragraphs = []
    for block in _BLOCK_BREAK_RE.split(normalized):
        line = _INLINE_BREAK_RE.sub(" ", block).strip()
        line = _MULTISPACE_RE.sub(" ", line)
        line = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", line)
        line = _SPACE_AFTER_OPEN_RE.sub(r"\1", line)
        if line:
            paragraphs.append(line)

    return "\n\n".join(paragraphs)


def normalize_scraped_paragraphs(paragraphs: list[str]) -> str:
    """Normalize a paragraph list while preserving paragraph boundaries."""
    cleaned = [normalize_scraped_text(paragraph) for paragraph in paragraphs]
    return "\n\n".join(part for part in cleaned if part)


def format_local_timestamp(value: object) -> str:
    """Return a saved time as date and time on this PC's clock."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    return parsed.strftime("%Y-%m-%d %H:%M")
