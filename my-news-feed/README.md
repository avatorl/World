# News feed of World

The news pages that World shows when you click the date and time on its strip: news from NASA, and any sites that you add yourself. An AI sorts and summarises the articles by your interests. Everything stays on this PC, except the article texts sent to the AI service.

## Using it

- The tabs at the top (or number keys) switch between sites. `r` refreshes the site you are looking at, **Refresh All** all of them. `?` lists all keys.
- **Category buttons** filter the articles. Click a star to feature a category or to move it to "Other categories".
- Each article has its tags, the AI's summary, its relevance to you in percent, and "read more" for the text. `+` and `−` (also on the keyboard) both close it: `+` asks for more like it, `−` for less. Closed articles are under **Hidden posts**, where `↩` brings one back and forgets its vote.
- **It learns from you.** At night, before the new articles are sorted, the AI adjusts the description of your interests to your `+` and `−` clicks, separately for each site. The gear next to a site's name shows that text and the last change, and can put the former text back.
- Below the articles, a dashed frame shows three random ones that the AI ranked below your limit, greyed out, so that you can check it: `−` if it was right, `+` if not. The choice changes daily.
- All other articles below the relevance limit are at the bottom, behind **Show … non-relevant posts**. The gear next to a site's name changes your interests, that limit, and how many days articles are kept.
- The gear at the top right chooses the two AI models and which sites are shown.

World refreshes all sites at three o'clock at night. If the PC is off then, it does so after the next start. Only new articles are read and sent to the AI.

## The AI

Two AI models share the work, each chosen with the gear at the top right:

| Job | Default | Alternative from OpenAI |
|---|---|---|
| Sorting and summarising the news | newest Claude Haiku | newest GPT Luna |
| Learning your interests from `+` and `−` | newest Claude Sonnet | newest GPT Sol |

The second is stronger and costs more per word, but it gets little to read. The newest models are looked up once a day, so no model name has to be changed. Both jobs use the same key if they use the same company. Each service needs its own key, saved encrypted. Run this in PowerShell and paste the key when asked (for OpenAI, use the file name `openai.key.xml`):

```powershell
$folder = New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\world-news-feed"
Read-Host "Paste the key" -AsSecureString | Export-Clixml "$folder\anthropic.key.xml"
```

The key is stored in `%LOCALAPPDATA%\world-news-feed` and opens only for the same Windows user on the same PC. An OpenAI key must be allowed to list models. Without a key, articles still arrive, but without tags and summaries; the page says so.

Haiku costs more for requests over 100,000 tokens. The feed never sends one that large: a group of 10 articles has about 5,000 tokens, and anything over 90,000 bytes is refused before it is sent.

## The database

There is nothing to set up. At the first start the program creates an empty database, `data/news.db`, and the first visit to a site collects its articles, which can take a few minutes. The database stays on your PC and is never published. To start again from nothing, close World and move that file away.

## Adding your own sites

New sites are added to the `news_feed` folder. The tabs, number keys and settings follow by themselves. NASA is the example to follow. Before you add a site, check that its terms allow programs to read it: you are responsible for how you use this tool. Prefer the official feed (RSS) if the site has one.

### A site with an RSS feed

No scraper is needed, only three additions. Change the names and addresses.

1. In `blogs.py`, add the site to `BLOGS`. The article texts are taken from the feed.

```python
    "myblog": Blog("myblog", "https://blog.example.com/", "https://blog.example.com/feed/", "My Blog"),
```

   If the feed has only summaries and the site allows reading its pages, add where the text is on an article's page, as a CSS selector: `"My Blog", ".entry-content"`.

2. In `ai_prompts.py`, add what the AI is told. Keep the names in quotes and the last line as they are: the program relies on them.

```python
MYBLOG_PROMPT = """You categorize posts from My Blog. For each article the user provides, return a JSON object with:
- "index": the article number (integer)
- "ai_categories": list of 1-3 labels from: Product, Tutorial, Company, Event
- "ai_summary": concise summary in English, max 500 characters
- "ai_relevance": one of: "product", "sponsored" (advertising, never shown), "other"
- "relevant": decimal between 0.0 (irrelevant) and 1.0 (highly relevant), following the relevance policy below
Put the objects of all articles in "articles"."""
```

3. In `news_feeds.py`, import `MYBLOG_PROMPT` and add the site to `BUILT_IN_FEEDS`. The tabs follow the order of this list.

```python
    NewsFeedSpec(
        slug="myblog",                      # short name: in the page's address and the database
        label="My Blog",
        source_name="My Blog",
        source_url="https://blog.example.com/",
        collect=partial(collect_blog, BLOGS["myblog"]),
        system_prompt=MYBLOG_PROMPT,
        store=FeedStore("myblog"),          # the same short name
        default_custom_instructions="I'm interested in new products. I'm not interested in events.",
        max_age_days=30,                    # how long articles are kept
        tab="My Blog",
        group="Tech",                       # the group of tabs
    ),
```

Then restart World. The first visit to the new tab collects the articles.

### A site without a feed: your own scraper

Write a function that reads the site and returns the new articles, for example in `news_feed/mysite.py`:

```python
"""Reads My Site: the front page lists the articles, and each new one is read from its own page."""
from datetime import UTC, datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from news_feed.http_client import make_client, polite_get
from news_feed.models import NewsArticle, NewsSnapshot

SITE = "https://news.example.com/"


def collect_mysite(known_urls=frozenset(), max_age_days=None):
    """Return the articles that aren't saved yet. known_urls has the addresses of the saved ones."""
    now, articles, warnings = datetime.now(UTC), [], []
    with make_client("mysite") as client:
        front = polite_get(client, SITE)
        front.raise_for_status()
        links = BeautifulSoup(front.text, "html.parser").select("h2 a[href]")
        # Each address once, in the order of the page, and not more than 20.
        for url in list(dict.fromkeys(urljoin(SITE, link["href"]) for link in links))[:20]:
            if url in known_urls:
                continue
            try:
                answer = polite_get(client, url, referer=SITE)
                answer.raise_for_status()
                page = BeautifulSoup(answer.text, "html.parser")
                date = page.select_one("time[datetime]")
                articles.append(NewsArticle(
                    url=url,
                    title=page.h1.get_text(" ", strip=True),
                    teaser="",
                    full_text="\n\n".join(p.get_text(" ", strip=True) for p in page.select("article p")),
                    site_category="",
                    ai_categories=[], ai_summary="", ai_relevance="",      # filled in by the AI
                    published_at=date["datetime"] if date else "",
                    scraped_at=now,
                ))
            except Exception as problem:    # one bad article must not stop the others
                warnings.append(f"This article could not be read: {url} ({problem})")
    return NewsSnapshot(generated_at=now, articles=articles, warnings=warnings)
```

Then follow steps 2 and 3 above. In `news_feeds.py`, also add `from news_feed.mysite import collect_mysite`, and use `collect=collect_mysite`.

- Change `"h2 a[href]"`, `"time[datetime]"` and `"article p"` to where the links, the date and the text are on that site.
- Skip the `known_urls`. Otherwise every refresh reads all articles again and pays the AI for them again.
- `polite_get` waits a little after each page and tries again if the site is busy.
- For a site in another language, use for example `make_client("mysite", language="de-DE,de;q=0.9")`.

Git ignores new files in `my-news-feed`, so that nothing is published by accident. To include your scraper in a commit, add a line for it to `.gitignore`, such as `!/my-news-feed/news_feed/mysite.py`.

## Technical details

- Python 3.11 or newer. To install the libraries, run this in the `my-news-feed` folder: `python -m venv .venv`, then `.venv\Scripts\python -m pip install -e . pytest`.
- World starts the server (`python -m news_feed.main`) on a free port and keeps it running until World ends. Started by hand, it is at `http://127.0.0.1:8000`. Don't run both at once: both would refresh the sites and pay the AI twice.
- `news_feeds.py` lists the news sites and `ai_prompts.py` the instructions for the AI. `ai_model.py` has the AI services, `ai.py` the requests. `blogs.py` reads official feeds (RSS).
- `static/world.css` gives the pages World's look, on top of `styles.css`.
- Articles, preferences and the refresh log are in one SQLite database, `data/news.db` (`database.py`). SQLite is part of Python. To make a backup, close World and copy that file.
- NASA is read only from its official feed, without opening its pages. NASA content is generally not subject to copyright in the United States, and NASA asks to be named as the source ([its rules](https://www.nasa.gov/nasa-brand-center/images-and-media/)). NASA does not endorse this app. The "Astronomy Picture of the Day" is left out, because its pictures often have other owners.
- `http_client.py` tells every site openly that a news reader is asking (`World-news-reader`).
- Votes are in the table `votes`. `learn_interests` in `ai.py` sends the new ones in groups of ten with the current text; the instructions are `LEARN_INTERESTS_PROMPT`. Only `/refresh-all` does this (the nightly refresh and **Refresh All**). The last 100 changes of each site are kept in the database.
- Tests: `.venv\Scripts\python -m pytest`. They don't use the network or the AI.
