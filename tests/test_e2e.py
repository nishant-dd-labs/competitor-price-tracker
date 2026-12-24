"""End-to-end tests: real Chromium against a real local storefront."""

import json
from decimal import Decimal

import httpx
import pytest
from openpyxl import load_workbook

from price_tracker.pipeline import run_once
from price_tracker.robots import RobotsDisallowedError
from price_tracker.scraper import CatalogScraper


def test_js_rendered_pagination_and_dedupe(store, make_settings):
    assert "SKU-" not in httpx.get(store.url).text, "the HTML shell must not contain products"

    result = CatalogScraper(make_settings()).crawl()

    assert result.pages_crawled == 3
    assert result.rows_seen == 26
    assert result.duplicates_skipped == 1
    assert result.rows_rejected == 0
    assert [item.sku for item in result.products] == [f"SKU-{n:03d}" for n in range(1, 26)]
    for item in result.products:
        assert None not in item.model_dump().values()
        assert item.price > 0
        assert str(item.product_url) == f"{store.url}/products/{item.sku}"


def test_no_change_run_emits_zero_alerts(make_settings):
    settings = make_settings()

    baseline = run_once(settings)
    repeat = run_once(settings)

    assert baseline.ok and repeat.ok
    assert baseline.alerts == repeat.alerts == []
    assert not (settings.output_dir / "alerts.jsonl").exists()
    assert _rows(load_workbook(repeat.report_location)["Price_Diff_Alerts"]) == []


def test_price_drop_and_stock_flip_alerts(store, make_settings):
    settings = make_settings()
    run_once(settings)
    store.mutate(
        {"sku": "SKU-001", "price": 130.24},  # 148.00 less 12%
        {"sku": "SKU-002", "price": 62.72},  # 64.00 less 2%, under the threshold
        {"sku": "SKU-003", "in_stock": False},
    )

    outcome = run_once(settings)

    assert [(alert.sku, alert.change) for alert in outcome.alerts] == [
        ("SKU-001", "PRICE_DROP"),
        ("SKU-003", "OUT_OF_STOCK"),
    ]
    drop = outcome.alerts[0]
    assert (drop.old_price, drop.new_price) == (Decimal("148.00"), Decimal("130.24"))
    assert drop.drop_pct == Decimal("12.00")

    lines = (settings.output_dir / "alerts.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["sku"] for line in lines] == ["SKU-001", "SKU-003"]


def test_robots_txt_blocks_disallowed_path(store, make_settings):
    settings = make_settings("/private-catalog")

    with pytest.raises(RobotsDisallowedError):
        CatalogScraper(settings).crawl()
    outcome = run_once(settings)

    assert outcome.summary.status == "blocked"
    assert not outcome.ok
    assert set(store.requested_paths) == {"/robots.txt"}, "no page may be requested"


def test_workbook_tabs_and_run_logs(store, make_settings):
    settings = make_settings()
    run_once(settings)
    store.mutate({"sku": "SKU-001", "price": 130.24}, {"sku": "SKU-003", "in_stock": False})
    outcome = run_once(settings)

    workbook = load_workbook(outcome.report_location)
    assert workbook.sheetnames == ["Latest_Catalog", "Price_Diff_Alerts", "Run_Logs"]
    catalog, alerts, runs = (_rows(sheet) for sheet in workbook)

    assert list(catalog[0]) == [
        "SKU", "Title", "Price", "Currency", "Stock", "Product URL", "Scraped At (UTC)",
    ]
    assert list(alerts[0]) == [
        "Detected At (UTC)", "Change", "SKU", "Title", "Old Price", "New Price", "Drop %",
        "Currency", "Product URL", "Run ID",
    ]
    assert list(runs[0]) == [
        "Run ID", "Status", "Started At (UTC)", "Seconds", "Pages", "Rows", "Products",
        "Duplicates", "Rejected", "Price Drops", "Stock Flips", "Target URL", "Error",
    ]
    # A stock flip has no drop percentage and a successful run has no error.
    optional = {"Drop %", "Error"}
    for row in catalog + alerts + runs:
        assert [name for name, value in row.items() if value is None and name not in optional] == []

    assert len(catalog) == 25
    assert catalog[0]["SKU"] == "SKU-001"
    assert catalog[0]["Price"] == pytest.approx(130.24)
    assert catalog[2]["Stock"] == "Out of stock"
    assert {row["Change"] for row in alerts} == {"PRICE_DROP", "OUT_OF_STOCK"}
    assert len(alerts) == 2

    assert [row["Run ID"] for row in runs][0] == outcome.summary.run_id, "newest run comes first"
    assert [row["Status"] for row in runs] == ["success", "success"]
    assert [(row["Price Drops"], row["Stock Flips"]) for row in runs] == [(1, 1), (0, 0)]
    assert all(row["Products"] == 25 and row["Duplicates"] == 1 for row in runs)


def _rows(sheet) -> list[dict]:
    header, *rows = sheet.iter_rows(values_only=True)
    return [dict(zip(header, row, strict=True)) for row in rows]
