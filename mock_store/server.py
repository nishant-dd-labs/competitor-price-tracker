"""Mock storefront. Products reach the page only through client-side JavaScript.

Run it with `python -m mock_store.server`.
"""

import argparse
import asyncio
from html import escape
from pathlib import Path
from string import Template
from typing import Annotated

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from mock_store.catalog import PAGES, fresh_catalog

STATIC_DIR = Path(__file__).parent / "static"
API_DELAY_SECONDS = 0.1

ROBOTS_TXT = """\
User-agent: *
Disallow: /private-catalog
Allow: /
"""


class ProductChange(BaseModel):
    """A new price, stock state, or both for one SKU."""

    model_config = ConfigDict(extra="forbid")

    sku: str
    price: float | None = Field(default=None, gt=0)
    in_stock: bool | None = None


def create_app() -> FastAPI:
    """Build a storefront with its own catalog, so parallel instances stay independent."""
    app = FastAPI(title="Halden Tool Works (mock)", docs_url=None, redoc_url=None)
    app.state.catalog = fresh_catalog()
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    product_page = Template((STATIC_DIR / "product.html").read_text(encoding="utf-8"))

    @app.get("/", response_class=FileResponse)
    async def shell() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/products")
    async def products(page: Annotated[int, Query(ge=1)] = 1) -> dict:
        await asyncio.sleep(API_DELAY_SECONDS)
        skus = PAGES[page - 1] if page <= len(PAGES) else []
        return {
            "page": page,
            "total_pages": len(PAGES),
            "currency": "USD",
            "products": [app.state.catalog[sku] for sku in skus],
        }

    @app.get("/products/{sku}", response_class=HTMLResponse)
    async def product(sku: str) -> str:
        item = app.state.catalog.get(sku)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Unknown SKU: {sku}")
        return product_page.substitute(
            sku=escape(item["sku"]),
            title=escape(item["title"]),
            spec=escape(item["spec"]),
            price=f"${item['price']:,.2f}",
            stock="In stock" if item["in_stock"] else "Out of stock",
            stock_state="in" if item["in_stock"] else "out",
        )

    @app.get("/robots.txt", response_class=PlainTextResponse)
    async def robots() -> str:
        return ROBOTS_TXT

    @app.get("/private-catalog", response_class=PlainTextResponse)
    async def private_catalog() -> str:
        return "Trade price list. Crawlers are asked to stay out by robots.txt.\n"

    @app.post("/admin/mutate")
    async def mutate(changes: list[ProductChange]) -> dict:
        unknown = [change.sku for change in changes if change.sku not in app.state.catalog]
        if unknown:
            raise HTTPException(status_code=404, detail=f"Unknown SKU: {', '.join(unknown)}")
        for change in changes:
            app.state.catalog[change.sku].update(
                change.model_dump(exclude={"sku"}, exclude_none=True)
            )
        return {"updated": [app.state.catalog[change.sku] for change in changes]}

    @app.post("/admin/reset")
    async def reset() -> dict:
        app.state.catalog = fresh_catalog()
        return {"products": len(app.state.catalog)}

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the mock storefront.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
