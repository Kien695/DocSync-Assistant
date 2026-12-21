import logging
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests


ARTICLES_URL = "https://support.optisigns.com/api/v2/help_center/en-us/articles.json"
DEFAULT_LIMIT = 30
PAGE_SIZE = 15
MAX_ATTEMPTS = 3
MAX_RETRY_WAIT = 60
ARTICLE_FIELDS = ("id", "title", "body", "html_url", "created_at", "updated_at")
logger = logging.getLogger(__name__)


class ScraperError(RuntimeError):
    """The scraper could not finish reading the Zendesk API."""


def _retry_delay(retry_after: str | None, attempt: int) -> float:
    if retry_after:
        if retry_after.isascii() and retry_after.isdecimal():
            return int(retry_after)
        try:
            retry_at = parsedate_to_datetime(retry_after)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, OverflowError):
            logger.warning("Invalid Retry-After header. Using backoff.")
    return 2 ** (attempt - 1)


def _fetch_page(session: requests.Session, url: str, page_number: int) -> dict:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        retry_after = None
        logger.info("Requesting page %d (attempt %d/%d).", page_number, attempt, MAX_ATTEMPTS)
        try:
            response = session.get(url, timeout=15, allow_redirects=False)
        except (requests.Timeout, requests.ConnectionError) as error:
            failure = f"{type(error).__name__}: {error}"
        except requests.RequestException as error:
            raise ScraperError(f"Page {page_number}: request failed: {error}") from error
        else:
            status = response.status_code
            if status == 200:
                try:
                    page = response.json()
                except ValueError as error:
                    raise ScraperError(f"Page {page_number}: invalid JSON.") from error
                if not isinstance(page, dict):
                    raise ScraperError(f"Page {page_number}: expected a JSON object.")
                return page

            failure = f"HTTP {status}"
            if status != 429 and not 500 <= status < 600:
                raise ScraperError(f"Page {page_number}: {failure}.")
            retry_after = response.headers.get("Retry-After")

        if attempt == MAX_ATTEMPTS:
            raise ScraperError(f"Page {page_number}: {failure} after {attempt} attempts.")

        delay = _retry_delay(retry_after, attempt)
        if delay > MAX_RETRY_WAIT:
            raise ScraperError(f"Page {page_number}: {failure}. Retry-After exceeds {MAX_RETRY_WAIT}s.")
        logger.warning("Page %d: %s. Retrying in %.1fs.", page_number, failure, delay)
        time.sleep(delay)


def _is_valid_article(article: object) -> bool:
    if not isinstance(article, dict):
        return False

    article_id = article.get("id")
    if type(article_id) is not int or article_id <= 0:
        return False

    for field in ("title", "body", "html_url"):
        value = article.get(field)
        if not isinstance(value, str) or not value.strip():
            return False

    try:
        source = urlsplit(article["html_url"])
    except ValueError:
        return False
    return source.scheme in ("http", "https") and bool(source.hostname)


def fetch_article(article_id: int) -> dict:
    """Fetch one public article by ID using the same retry policy as the list."""
    if type(article_id) is not int or article_id <= 0:
        raise ValueError("article_id must be a positive integer.")
    url = f"{ARTICLES_URL.removesuffix('.json')}/{article_id}.json"
    with requests.Session() as session:
        session.headers.update({"Accept": "application/json"})
        article = _fetch_page(session, url, 1).get("article")
    if not _is_valid_article(article) or article["id"] != article_id:
        raise ScraperError(f"Invalid Zendesk response for article {article_id}.")
    return {field: article.get(field) for field in ARTICLE_FIELDS}


def fetch_articles(limit: int | None = DEFAULT_LIMIT) -> list[dict]:
    """Return up to limit unique public articles, or all articles when limit is None."""
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("limit must be a positive integer or None.")

    page_size = PAGE_SIZE if limit is None else min(limit, PAGE_SIZE)
    url = f"{ARTICLES_URL}?page%5Bsize%5D={page_size}"
    visited_urls = set()
    seen_ids = set()
    articles = []
    pages_processed = duplicates = invalid = 0

    try:
        with requests.Session() as session:
            session.headers.update({"Accept": "application/json"})
            while url:
                if url in visited_urls:
                    raise ScraperError("Zendesk repeated a pagination URL.")
                visited_urls.add(url)

                page = _fetch_page(session, url, pages_processed + 1)
                page_articles = page.get("articles")
                if not isinstance(page_articles, list):
                    raise ScraperError("Expected an articles list in the Zendesk response.")
                pages_processed += 1

                for article in page_articles:
                    if not _is_valid_article(article):
                        invalid += 1
                        continue
                    article_id = article["id"]
                    if article_id in seen_ids:
                        duplicates += 1
                        continue

                    seen_ids.add(article_id)
                    articles.append({field: article.get(field) for field in ARTICLE_FIELDS})
                    if len(articles) == limit:
                        return articles

                meta = page.get("meta")
                if not isinstance(meta, dict) or type(meta.get("has_more")) is not bool:
                    raise ScraperError("Expected meta.has_more in the Zendesk response.")
                if not meta["has_more"]:
                    break

                links = page.get("links")
                url = links.get("next") if isinstance(links, dict) else None
                if not isinstance(url, str) or not url.startswith(
                    (f"{ARTICLES_URL}?", f"{ARTICLES_URL.removesuffix('.json')}?")
                ):
                    raise ScraperError("Missing or unexpected Zendesk links.next URL.")
    except ScraperError as error:
        logger.error("%s", error)
        raise
    finally:
        logger.info(
            "Pages processed: %d | Valid articles: %d | Duplicate IDs: %d | Invalid articles: %d",
            pages_processed,
            len(articles),
            duplicates,
            invalid,
        )

    return articles
