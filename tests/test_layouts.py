"""The other store layouts, crawled in real Chromium from small saved pages."""

import threading
from collections.abc import Callable, Iterator
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from price_tracker.config import Settings
from price_tracker.scraper import CatalogScraper, CrawlError


def woo_card(sku: str, title: str, price: str, stock: str = "instock") -> str:
    return f"""<li class="product type-product {stock} product-type-simple">
      <a href="/product/{sku.lower()}/" class="woocommerce-LoopProduct-link">
        <h2 class="woocommerce-loop-product__title">{title}</h2>
        <span class="price">{price}</span></a>
      <a href="#" class="button" data-product_sku="{sku}">Add to cart</a></li>"""


def woo_amount(value: str) -> str:
    return f'<span class="woocommerce-Price-amount amount"><bdi><span>$</span>{value}</bdi></span>'


def woo_page(cards: str, next_href: str | None = None) -> str:
    link = f'<a class="next page-numbers" href="{next_href}">Next</a>' if next_href else ""
    # Storefront repeats the page links above and below the products.
    return f'<nav>{link}</nav><ul class="products columns-3">{cards}</ul><nav>{link}</nav>'


def book_card(slug: str, title: str, price: str, stock: str = "In stock") -> str:
    return f"""<article class="product_pod">
      <h3><a href="catalogue/{slug}/index.html" title="{title}">{title[:8]}...</a></h3>
      <p class="price_color">{price}</p>
      <p class="instock availability"><i class="icon-ok"></i>
        {stock}
      </p></article>"""


@pytest.fixture
def serve() -> Iterator[Callable[[dict[str, str]], tuple[str, list[str]]]]:
    """Serve the given pages. Returns the address and the paths that were asked for."""
    servers = []

    def start(pages: dict[str, str]) -> tuple[str, list[str]]:
        requested: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                requested.append(self.path)
                is_robots = self.path == "/robots.txt"
                body = "User-agent: *\nAllow: /\n" if is_robots else pages.get(self.path)
                self.send_response(404 if body is None else 200)
                kind = "text/plain" if is_robots else "text/html"
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                self.end_headers()
                self.wfile.write((body or "").encode())

            def log_message(self, *args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}", requested

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def crawl(url: str, layout: str):
    settings = Settings(
        _env_file=None,
        target_url=url,
        store_layout=layout,
        min_delay_seconds=0,
        max_delay_seconds=0,
        retry_backoff_seconds=0,
    )
    return CatalogScraper(settings).crawl()


def test_woocommerce_pages_sale_price_and_stock(serve) -> None:
    sale = f"<del>{woo_amount('148.00')}</del> <ins>{woo_amount('130.24')}</ins>"
    url, requested = serve(
        {
            "/shop/": woo_page(
                woo_card("PLN-4", "Smoothing Plane", sale)
                + woo_card("CHS-25", "Bevel-Edge Chisel", woo_amount("1,064.00")),
                "/shop/page/2/",
            ),
            "/shop/page/2/": woo_page(
                woo_card("SAW-15", "Dovetail Saw", woo_amount("119.00"), "outofstock")
            ),
        }
    )
    result = crawl(f"{url}/shop/", "woocommerce")

    found = {p.sku: p for p in result.products}
    assert set(found) == {"PLN-4", "CHS-25", "SAW-15"}
    assert found["PLN-4"].price == Decimal("130.24")
    assert found["CHS-25"].price == Decimal("1064.00")
    assert [found[sku].in_stock for sku in ("PLN-4", "CHS-25", "SAW-15")] == [True, True, False]
    assert str(found["SAW-15"].product_url) == f"{url}/product/saw-15/"
    assert result.rows_rejected == 0
    assert "/shop/page/2/" in requested


def test_books_pages_sku_and_full_title(serve) -> None:
    url, _ = serve(
        {
            "/": book_card("a-light-in-the-attic_1000", "A Light in the Attic", "£51.77")
            + '<ul class="pager"><li class="next"><a href="catalogue/page-2.html">next</a></li></ul>',
            "/catalogue/page-2.html": book_card(
                "soumission_998", "Soumission", "£50.10", "Out of stock"
            ).replace('href="catalogue/', 'href="'),
        }
    )
    result = crawl(f"{url}/", "books")

    found = {p.sku: p for p in result.products}
    assert set(found) == {"a-light-in-the-attic_1000", "soumission_998"}
    first, second = found["a-light-in-the-attic_1000"], found["soumission_998"]
    assert (first.title, first.price, first.currency) == (
        "A Light in the Attic",
        Decimal("51.77"),
        "GBP",
    )
    assert (first.in_stock, second.in_stock) == (True, False)
    assert str(second.product_url) == f"{url}/catalogue/soumission_998/index.html"


@pytest.mark.parametrize("layout", ["woocommerce", "books"])
def test_next_link_to_another_site_fails_the_run(serve, layout: str) -> None:
    other_url, other_requested = serve({})
    page = {
        "woocommerce": woo_page(
            woo_card("PLN-4", "Smoothing Plane", woo_amount("148.00")), f"{other_url}/shop/"
        ),
        "books": book_card("soumission_998", "Soumission", "£50.10")
        + f'<ul><li class="next"><a href="{other_url}/">next</a></li></ul>',
    }[layout]
    url, _ = serve({"/": page})

    with pytest.raises(CrawlError, match="another site"):
        crawl(f"{url}/", layout)
    assert other_requested == []
