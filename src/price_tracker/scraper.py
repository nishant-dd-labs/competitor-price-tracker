"""Headless Chromium crawler for a JavaScript-rendered, paginated catalog."""

import logging
import random
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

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
    """Where things are on the page. Add an entry to LAYOUTS to track another store.

    "selector@name" reads an attribute instead of the text. "@name" reads it from the card itself.
    """

    # Matches only once page {page} has finished rendering.
    ready: str = '#catalog[data-page="{page}"][aria-busy="false"] .product'
    product: str = "#catalog .product"
    next_button: str = "#next-page"
    sku: str = ".product-sku"
    title: str = ".product-title"
    price: str = ".product-price"
    stock: str = ".product-stock"
    link: str = "a.product-link@href"
    # If set, only the first group of this pattern counts as the SKU.
    sku_pattern: str | None = None
    # Words that say whether a product can be bought. One of them has to be there.
    stock_labels: Mapping[str, bool] = field(default_factory=lambda: STOCK_LABELS)
    # False: the store swaps the products in place after a click on `next_button`.
    # True: `next_button` is a plain link, and every page has its own address.
    paged_by_link: bool = False


LAYOUTS = {
    "demo": StoreSelectors(),
    "woocommerce": StoreSelectors(
        ready="ul.products li.product",
        product="ul.products li.product",
        next_button="a.next.page-numbers",
        sku="a.button@data-product_sku",
        title=".woocommerce-loop-product__title",
        # A product on sale shows two prices. The one inside <ins> is the one to pay.
        price=".price ins .amount, .price > .amount",
        stock="@class",
        link="a.woocommerce-LoopProduct-link@href",
        stock_labels={"instock": True, "outofstock": False},
        paged_by_link=True,
    ),
    "books": StoreSelectors(
        ready="article.product_pod",
        product="article.product_pod",
        next_button="li.next a",
        sku="h3 a@href",
        title="h3 a@title",
        price=".price_color",
        stock=".availability",
        link="h3 a@href",
        sku_pattern=r"([^/]+)/index\.html$",
        paged_by_link=True,
    ),
}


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
(cards, selectors) => cards.map((card) => Object.fromEntries(
  Object.entries(selectors).map(([name, where]) => {
    const [selector, attribute] = where.split("@");
    const element = selector ? card.querySelector(selector) : card;
    const value = attribute ? element?.getAttribute(attribute) : element?.textContent;
    return [name, value?.trim() ?? null];
  })
))
"""


def parse_price(text: str) -> tuple[Decimal, str]:
    """Turn a displayed price such as "$1,249.00" into an amount and a currency code."""
    match = re.fullmatch(r"([$€£])\s*(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?", text.strip())
    if match is None:
        raise ValueError(f"unreadable price: {text!r}")
    symbol, whole, cents = match.groups()
    return Decimal(whole.replace(",", "") + (cents or "")), CURRENCY_SYMBOLS[symbol]


def parse_stock(text: str, labels: Mapping[str, bool]) -> bool:
    """Read a label such as "In stock", or a list of class names that contains one."""
    found = {labels[word] for word in (text.lower(), *text.lower().split()) if word in labels}
    if len(found) != 1:
        raise ValueError(f"unknown stock label: {text!r}")
    return found.pop()


def parse_card(
    card: dict[str, str | None], page_url: str, selectors: StoreSelectors | None = None
) -> ProductSnapshot:
    """Validate one card. Raises ValueError if any field is missing or unreadable."""
    selectors = selectors or StoreSelectors()
    missing = [name for name, value in card.items() if not value]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    sku = card["sku"]
    if selectors.sku_pattern:
        match = re.search(selectors.sku_pattern, sku)
        if match is None:
            raise ValueError(f"unreadable SKU: {sku!r}")
        sku = match[1]
    price, currency = parse_price(card["price"])
    return ProductSnapshot(
        sku=sku,
        title=card["title"],
        price=price,
        currency=currency,
        in_stock=parse_stock(card["stock"], selectors.stock_labels),
        product_url=urljoin(page_url, card["link"]),
        scraped_at=datetime.now(UTC),
    )


class CatalogScraper:
    """Walks a catalog from its first page to its last."""

    def __init__(self, settings: Settings, selectors: StoreSelectors | None = None) -> None:
        self._settings = settings
        self._selectors = selectors or LAYOUTS[settings.store_layout]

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
                    resume_url = self._next_address(page, url, policy)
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
                if number == 1 or attempt > 1 or self._selectors.paged_by_link:
                    self._goto(page, resume_url)
                if number > 1 and not self._selectors.paged_by_link:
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

    def _next_address(self, page: Page, start_url: str, policy: RobotsPolicy) -> str:
        """Where the next page is loaded from: its own address, or this page if a click changes it."""
        if not self._selectors.paged_by_link:
            return page.url
        href = page.locator(self._selectors.next_button).first.get_attribute("href")
        address = urljoin(page.url, href or "")
        if urlsplit(address).netloc != urlsplit(start_url).netloc:
            raise CrawlError(f"The next page is on another site: {address}")
        policy.require_allowed(address)
        return address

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
                snapshot = parse_card(card, page.url, selectors)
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
        # A store may repeat its page links above and below the products.
        button = page.locator(self._selectors.next_button)
        return button.count() > 0 and button.first.is_enabled()

    def _pause(self, crawl_delay: float) -> None:
        settings = self._settings
        delay = random.uniform(settings.min_delay_seconds, settings.max_delay_seconds)
        time.sleep(max(delay, crawl_delay))


def _reason(error: ValueError) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(f"{item['loc'][0]}: {item['msg']}" for item in error.errors())
    return str(error)
