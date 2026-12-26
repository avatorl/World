"""Reads sites that have an official feed (RSS), such as NASA.

The feed lists the newest articles, often with their full text. For a feed with
only summaries, each new article can be read from its own page (text_selector).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx
from bs4 import BeautifulSoup

from news_feed.config import NASA_FEED_URL, NASA_URL
from news_feed.http_client import make_client, polite_get
from news_feed.models import NewsArticle, NewsSnapshot
from news_feed.text_utils import normalize_scraped_text


@dataclass(frozen=True, slots=True)
class Blog:
    """What differs from blog to blog."""

    client: str                 # short name
    url: str
    feed_url: str
    category: str               # shown on the articles
    # Where the text is on an article's page. Empty: only the feed is read, no pages.
    text_selector: str = ""
    # Categories in the feed that say nothing, because all posts have them.
    # None means that the feed's categories aren't used at all.
    ignored_categories: frozenset[str] | None = None
    # Articles with one of these categories in the feed are left out.
    skipped_categories: frozenset[str] = frozenset()
    connect: Callable[[str], httpx.Client] = make_client


BLOGS = {
    # The "Astronomy Picture of the Day" is left out: it is about a picture, often with another owner.
    "nasa": Blog("nasa", NASA_URL, NASA_FEED_URL, "NASA", skipped_categories=frozenset({"APOD"})),
}


class BlogScraper:
    """Reads one of the blogs."""

    def __init__(self, blog: Blog) -> None:
        self.blog = blog
        self.client = blog.connect(blog.client)

    def close(self) -> None:
        """End the connection to the site."""
        self.client.close()

    def fetch_snapshot(
        self,
        known_urls: frozenset[str] = frozenset(),
        max_age_days: int | None = None,
    ) -> NewsSnapshot:
        """Read the posts that aren't saved yet and aren't too old.

        A post that can't be read becomes a warning on the page and doesn't stop the rest.
        """
        generated_at = datetime.now(UTC)
        warnings: list[str] = []

        try:
            rss_items = self._parse_rss()
        except Exception as exc:
            warnings.append(f"RSS feed fetch failed: {exc}")
            return NewsSnapshot(generated_at=generated_at, articles=[], warnings=warnings)

        cutoff = (
            datetime.now(UTC) - timedelta(days=max_age_days)
            if max_age_days is not None
            else None
        )
        articles: list[NewsArticle] = []
        for item in rss_items:
            url = item.get("link", "")
            if url in known_urls:
                continue
            if cutoff and item.get("pub_date") and item["pub_date"] < cutoff:
                continue
            try:
                article = self._fetch_article(item, generated_at)
                if article:
                    articles.append(article)
            except Exception as exc:
                warnings.append(f"Article fetch failed ({url}): {exc}")

        return NewsSnapshot(generated_at=generated_at, articles=articles, warnings=warnings)

    def _parse_rss(self) -> list[dict]:
        """Return the posts listed in the blog's feed, with title, address, summary and date."""
        response = polite_get(self.client, self.blog.feed_url)
        response.raise_for_status()

        root = ET.fromstring(response.text)
        items: list[dict] = []
        for item_el in root.findall(".//item"):
            title = item_el.findtext("title", "").strip()
            link = item_el.findtext("link", "").strip()
            description = item_el.findtext("description", "").strip()
            pub_date_str = item_el.findtext("pubDate", "").strip()

            teaser = ""
            if description:
                soup = BeautifulSoup(description, "html.parser")
                teaser = soup.get_text(separator=" ", strip=True)

            pub_date = None
            pub_date_display = ""
            if pub_date_str:
                try:
                    pub_date = parsedate_to_datetime(pub_date_str)
                    pub_date_display = pub_date.strftime("%Y-%m-%d")
                except (ValueError, TypeError):
                    pub_date_display = pub_date_str

            names = {(category.text or "").strip() for category in item_el.findall("category")}
            if names & self.blog.skipped_categories:
                continue
            categories = [
                category.text.strip()
                for category in item_el.findall("category")
                if self.blog.ignored_categories is not None and category.text
                and category.text.strip() not in self.blog.ignored_categories
            ]
            items.append({
                "site_category": ", ".join(categories) or self.blog.category,
                "title": title,
                "link": link,
                "teaser": teaser,
                "content": item_el.findtext("{http://purl.org/rss/1.0/modules/content/}encoded", ""),
                "pub_date": pub_date,
                "pub_date_display": pub_date_display,
            })

        return items

    def _fetch_article(self, item: dict, scraped_at: datetime) -> NewsArticle | None:
        """Take the full text of one post from the feed, or from its page if the blog has a text_selector."""
        url = item["link"]
        if not url:
            return None

        if not self.blog.text_selector:
            full_text = self._extract_body(BeautifulSoup(item["content"], "html.parser"))
        else:
            response = polite_get(self.client, url, referer=self.blog.url)
            if response.status_code == 403 and item["teaser"]:
                # The site doesn't allow programs to read the page. Its official
                # feed already gave us the title and a summary, so use those.
                full_text = ""
            else:
                response.raise_for_status()
                soup = BeautifulSoup(response.text, "html.parser")
                full_text = self._extract_body(soup)

        return NewsArticle(
            url=url,
            title=item["title"],
            teaser=item["teaser"],
            full_text=full_text,
            site_category=item["site_category"],
            ai_categories=[],
            ai_summary="",
            ai_relevance="",
            published_at=item["pub_date_display"],
            scraped_at=scraped_at,
        )

    def _extract_body(self, soup: BeautifulSoup) -> str:
        """Return the text of a post without menus, pictures and buttons."""
        selector = self.blog.text_selector
        body = (soup.select_one(selector) if selector else None) or soup.select_one("article") or soup
        for tag in body.find_all(
            ["header", "nav", "script", "style", "aside", "figure",
             "footer", "svg", "button", "form", "noscript"]
        ):
            tag.decompose()

        paragraphs: list[str] = []
        for p in body.find_all("p"):
            text = normalize_scraped_text(p.get_text(" ", strip=True))
            if text and len(text) > 20:
                paragraphs.append(text)

        return normalize_scraped_text("\n\n".join(paragraphs))


def collect_blog(
    blog: Blog,
    known_urls: frozenset[str] = frozenset(),
    max_age_days: int | None = None,
) -> NewsSnapshot:
    """Read the new posts of a blog."""
    scraper = BlogScraper(blog)
    try:
        return scraper.fetch_snapshot(known_urls=known_urls, max_age_days=max_age_days)
    finally:
        scraper.close()
