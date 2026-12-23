"""Validated records passed between the crawler, the differ and the sinks."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    PlainSerializer,
    StringConstraints,
)

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
# Exact in Python, plain numbers in JSON.
Number = PlainSerializer(float, return_type=float, when_used="json")
Price = Annotated[Decimal, Field(gt=0), Number]


class Record(BaseModel):
    """Base for all records: no type coercion, no unknown fields, no mutation."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class ProductSnapshot(Record):
    """One product as seen during one crawl."""

    sku: NonEmptyStr
    title: NonEmptyStr
    price: Price
    currency: CurrencyCode
    in_stock: bool
    product_url: HttpUrl
    scraped_at: AwareDatetime


class DiffAlert(Record):
    """A change worth telling someone about."""

    run_id: NonEmptyStr
    detected_at: AwareDatetime
    alert_type: Literal["price_drop", "stock_flip"]
    change: Literal["PRICE_DROP", "OUT_OF_STOCK", "BACK_IN_STOCK"]
    sku: NonEmptyStr
    title: NonEmptyStr
    currency: CurrencyCode
    old_price: Price
    new_price: Price
    drop_pct: Annotated[Decimal, Number] | None = None
    product_url: HttpUrl


class RunSummary(Record):
    """The outcome of one run, successful or not."""

    run_id: NonEmptyStr
    status: Literal["success", "failed", "blocked"]
    target_url: HttpUrl
    started_at: AwareDatetime
    finished_at: AwareDatetime
    pages_crawled: int = Field(default=0, ge=0)
    rows_seen: int = Field(default=0, ge=0)
    unique_products: int = Field(default=0, ge=0)
    duplicates_skipped: int = Field(default=0, ge=0)
    rows_rejected: int = Field(default=0, ge=0)
    price_drops: int = Field(default=0, ge=0)
    stock_flips: int = Field(default=0, ge=0)
    error: str | None = None
