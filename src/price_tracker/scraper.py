"""Headless Chromium crawler for a JavaScript-rendered, paginated catalog."""

import logging
import random
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urljoin

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright
from pydantic import ValidationError

from price_tracker.config import Settings
from price_tracker.robots import RobotsPolicy
from price_tracker.schemas import ProductSnapshot

logger = logging.getLogger(__name__)

CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP"}
STOCK_LABELS = {"in stock": True, "out of stock": False}


class CrawlError(RuntimeError):
    """The catalog could not be read completely."""


@dataclass(frozen=True)
class StoreSelectors:
    """Where things are on the page. Adapt this class to track another store."""

    # Matches only once page {page} has finished rendering.
    ready: str = '#catalog[data-page="{page}"][aria-busy="false"] .product'
    product: str = "#catalog .product"
    next_button: str = "#next-page"
    sku: str = ".product-sku"
    title: str = ".product-title"
    price: str = ".product-price"
    stock: str = ".product-stock"
    link: str = "a.product-link"


@dataclass
class CrawlResult:
    """Unique products plus the counts that go into the run log."""

    products: list[ProductSnapshot] = field(default_factory=list)
    pages_crawled: int = 0
    rows_seen: int = 0
    duplicates_skipped: int = 0
    rows_rejected: int = 0


# Reads every card in one call, so a re-render cannot mix two states of the page.
_READ_CARDS = """
(cards, selectors) => cards.map((card) => {
  const text = (selector) => card.querySelector(selector)?.textContent.trim() ?? null;
  return {
    sku: text(selectors.sku),
    title: text(selectors.title),
    price: text(selectors.price),
    stock: text(selectors.stock),
    href: card.querySelector(selectors.link)?.getAttribute("href") ?? null,
  };
})
"""


def parse_price(text: str) -> tuple[Decimal, str]:
    """Turn a displayed price such as "$1,249.00" into an amount and a currency code."""
    match = re.fullmatch(r"([$€£])\s*(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?", text.strip())
    if match is None:
        raise ValueError(f"unreadable price: {text!r}")
    symbol, whole, cents = match.groups()
    return Decimal(whole.replace(",", "") + (cents or "")), CURRENCY_SYMBOLS[symbol]


def parse_card(card: dict[str, str | None], page_url: str) -> ProductSnapshot:
    """Validate one card. Raises ValueError if any field is missing or unreadable."""
    missing = [name for name, value in card.items() if not value]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    stock = card["stock"].lower()
    if stock not in STOCK_LABELS:
        raise ValueError(f"unknown stock label: {card['stock']!r}")
    price, currency = parse_price(card["price"])
    return ProductSnapshot(
        sku=card["sku"],
        title=card["title"],
        price=price,
        currency=currency,
        in_stock=STOCK_LABELS[stock],
        product_url=urljoin(page_url, card["href"]),
        scraped_at=datetime.now(UTC),
    )


class CatalogScraper:
    """Walks a catalog from its first page to its last."""

    def __init__(self, settings: Settings, selectors: StoreSelectors | None = None) -> None:
        self._settings = settings
        self._selectors = selectors or StoreSelectors()

    def crawl(self) -> CrawlResult:
        """Return every product, or raise. A partial catalog is never returned."""
        settings = self._settings
        url = str(settings.target_url)
        policy = RobotsPolicy.fetch(url, settings.user_agent)
        policy.require_allowed(url)

        result = CrawlResult()
        seen: set[str] = set()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True, executable_path=settings.chromium_executable_path
            )
            try:
                page = browser.new_page(user_agent=settings.user_agent)
                page.set_default_timeout(settings.page_timeout_seconds * 1000)
                number = 1
                resume_url = url
                while True:
                    self._open_page(page, number, resume_url)
                    policy.require_allowed(page.url)
                    self._collect(page, result, seen)
                    if not self._has_next(page):
                        break
                    if number >= settings.max_pages:
                        raise CrawlError(f"Catalog is longer than MAX_PAGES={settings.max_pages}")
                    resume_url = page.url
                    number += 1
                    self._pause(policy.crawl_delay)
            finally:
                browser.close()

        if not result.products:
            raise CrawlError("Every row was rejected. The page layout has probably changed.")
        return result

    def _open_page(self, page: Page, number: int, resume_url: str) -> None:
        """Bring page `number` on screen, retrying with exponential backoff.

        A retry reloads the last page that worked and moves forward again from there.
        """
        attempts = self._settings.max_attempts
        for attempt in range(1, attempts + 1):
            try:
                if number == 1 or attempt > 1:
                    self._goto(page, resume_url)
                if number > 1:
                    page.wait_for_selector(self._selectors.ready.format(page=number - 1))
                    page.click(self._selectors.next_button)
                page.wait_for_selector(self._selectors.ready.format(page=number))
                return
            except (PlaywrightError, CrawlError) as error:
                reason = str(error).splitlines()[0]
                if attempt == attempts:
                    raise CrawlError(
                        f"Page {number} failed after {attempts} attempts: {reason}"
                    ) from error
                wait = self._settings.retry_backoff_seconds * 2 ** (attempt - 1)
                logger.warning(
                    "Page %d, attempt %d of %d failed (%s). Retrying in %.1fs",
                    number, attempt, attempts, reason, wait,
                )
                time.sleep(wait)

    @staticmethod
    def _goto(page: Page, url: str) -> None:
        response = page.goto(url, wait_until="domcontentloaded")
        if response is not None and response.status >= 400:
            raise CrawlError(f"{url} answered HTTP {response.status}")

    def _collect(self, page: Page, result: CrawlResult, seen: set[str]) -> None:
        selectors = self._selectors
        cards = page.eval_on_selector_all(
            selectors.product,
            _READ_CARDS,
            {
                "sku": selectors.sku,
                "title": selectors.title,
                "price": selectors.price,
                "stock": selectors.stock,
                "link": selectors.link,
            },
        )
        result.pages_crawled += 1
        result.rows_seen += len(cards)
        for card in cards:
            try:
                snapshot = parse_card(card, page.url)
            except ValueError as error:
                result.rows_rejected += 1
                logger.warning(
                    "Rejected row %s: %s", card.get("sku") or "without SKU", _reason(error)
                )
                continue
            if snapshot.sku in seen:
                result.duplicates_skipped += 1
                logger.info("Skipped duplicate %s", snapshot.sku)
                continue
            seen.add(snapshot.sku)
            result.products.append(snapshot)
        logger.info("Page %d: %d rows", result.pages_crawled, len(cards))

    def _has_next(self, page: Page) -> bool:
        button = page.locator(self._selectors.next_button)
        return button.count() > 0 and button.is_enabled()

    def _pause(self, crawl_delay: float) -> None:
        settings = self._settings
        delay = random.uniform(settings.min_delay_seconds, settings.max_delay_seconds)
        time.sleep(max(delay, crawl_delay))


def _reason(error: ValueError) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(f"{item['loc'][0]}: {item['msg']}" for item in error.errors())
    return str(error)
