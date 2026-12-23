"""Where results go: local files in mock mode, Google Sheets and a webhook in live mode."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import gspread
import httpx
from google.auth.exceptions import GoogleAuthError
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from price_tracker.config import Settings
from price_tracker.schemas import DiffAlert, ProductSnapshot, RunSummary

WORKBOOK_NAME = "price_tracker.xlsx"
ALERTS_NAME = "alerts.jsonl"
MESSAGE_LIMIT = 1900  # Discord rejects messages over 2000 characters.

Cell = str | int | float | Decimal | datetime | None


class DeliveryError(RuntimeError):
    """A destination did not accept the results."""


@dataclass(frozen=True)
class Report:
    """Everything the workbook shows."""

    catalog: Sequence[ProductSnapshot]
    alerts: Sequence[DiffAlert]
    runs: Sequence[RunSummary]


@dataclass(frozen=True)
class Tab:
    name: str
    columns: Sequence[tuple[str, int]]  # Header and width in characters.
    rows: Sequence[Sequence[Cell]]


class Sink(Protocol):
    def publish(self, report: Report) -> str:
        """Replace the three tabs and return where they are."""

    def send(self, alerts: Sequence[DiffAlert]) -> None:
        """Deliver new alerts."""


def build_tabs(report: Report) -> list[Tab]:
    """Lay the report out as the three tabs that both modes share."""
    return [
        Tab(
            "Latest_Catalog",
            [("SKU", 11), ("Title", 34), ("Price", 12), ("Currency", 10), ("Stock", 14),
             ("Product URL", 46), ("Scraped At (UTC)", 20)],
            [
                [item.sku, item.title, item.price, item.currency,
                 "In stock" if item.in_stock else "Out of stock",
                 str(item.product_url), item.scraped_at]
                for item in report.catalog
            ],
        ),
        Tab(
            "Price_Diff_Alerts",
            [("Detected At (UTC)", 20), ("Change", 16), ("SKU", 11), ("Title", 34),
             ("Old Price", 12), ("New Price", 12), ("Drop %", 9), ("Currency", 10),
             ("Product URL", 46), ("Run ID", 24)],
            [
                [alert.detected_at, alert.change, alert.sku, alert.title, alert.old_price,
                 alert.new_price, alert.drop_pct, alert.currency, str(alert.product_url),
                 alert.run_id]
                for alert in report.alerts
            ],
        ),
        Tab(
            "Run_Logs",
            [("Run ID", 24), ("Status", 10), ("Started At (UTC)", 20), ("Seconds", 9),
             ("Pages", 8), ("Rows", 8), ("Products", 10), ("Duplicates", 11), ("Rejected", 10),
             ("Price Drops", 12), ("Stock Flips", 12), ("Target URL", 34), ("Error", 60)],
            [
                [run.run_id, run.status, run.started_at,
                 round((run.finished_at - run.started_at).total_seconds(), 1),
                 run.pages_crawled, run.rows_seen, run.unique_products, run.duplicates_skipped,
                 run.rows_rejected, run.price_drops, run.stock_flips, str(run.target_url),
                 run.error]
                for run in report.runs
            ],
        ),
    ]


def describe_alert(alert: DiffAlert) -> str:
    """One line of plain text for a person."""
    label = f"{alert.sku} {alert.title}"
    if alert.change == "PRICE_DROP":
        return (
            f"Price drop: {label}, {alert.old_price:,.2f} to {alert.new_price:,.2f} "
            f"{alert.currency} (-{alert.drop_pct}%)"
        )
    state = "Back in stock" if alert.change == "BACK_IN_STOCK" else "Out of stock"
    return f"{state}: {label}, {alert.new_price:,.2f} {alert.currency}"


class LocalSink:
    """Mock mode: a styled workbook and an append-only alert log."""

    def __init__(self, output_dir: Path) -> None:
        self._output_dir = output_dir

    def publish(self, report: Report) -> str:
        workbook = Workbook()
        workbook.remove(workbook.active)
        for tab in build_tabs(report):
            _write_sheet(workbook.create_sheet(tab.name), tab)
        path = self._output_dir / WORKBOOK_NAME
        try:
            self._output_dir.mkdir(parents=True, exist_ok=True)
            workbook.save(path)
        except OSError as error:
            raise DeliveryError(f"Could not write {path}. Is it open in Excel?") from error
        return str(path)

    def send(self, alerts: Sequence[DiffAlert]) -> None:
        path = self._output_dir / ALERTS_NAME
        try:
            self._output_dir.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as file:
                for alert in alerts:
                    record = alert.model_dump(mode="json")
                    file.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as error:
            raise DeliveryError(f"Could not write {path}: {error.strerror}") from error


class LiveSink:
    """Live mode: the same tabs in a Google Sheet, alerts to Slack or Discord."""

    def __init__(self, settings: Settings) -> None:
        self._sheet_id = settings.sheet_id
        self._key_file = settings.google_service_account_file
        self._webhook_url = settings.alert_webhook_url.get_secret_value()

    def publish(self, report: Report) -> str:
        try:
            client = gspread.service_account(filename=str(self._key_file))
            spreadsheet = client.open_by_key(self._sheet_id)
            existing = {sheet.title: sheet for sheet in spreadsheet.worksheets()}
            for tab in build_tabs(report):
                values = [[header for header, _ in tab.columns]]
                values += [[_sheet_value(cell) for cell in row] for row in tab.rows]
                rows, columns = max(len(values), 2), len(tab.columns)
                values += [[""] * columns] * (rows - len(values))
                sheet = existing.get(tab.name) or spreadsheet.add_worksheet(
                    tab.name, rows=rows, cols=columns
                )
                sheet.resize(rows=rows, cols=columns)
                # RAW input: scraped text can never run as a formula.
                sheet.update(values, "A1", raw=True)
                sheet.freeze(rows=1)
                sheet.format("1:1", {"textFormat": {"bold": True}})
        except (gspread.exceptions.GSpreadException, GoogleAuthError, OSError, ValueError) as error:
            raise DeliveryError(
                f"Google Sheets update failed: {type(error).__name__}: {error}"
            ) from error
        return spreadsheet.url

    def send(self, alerts: Sequence[DiffAlert]) -> None:
        host = urlsplit(self._webhook_url).hostname or ""
        is_discord = host.endswith(("discord.com", "discordapp.com"))
        for message in _messages(alerts):
            if is_discord:
                payload = {"content": message, "allowed_mentions": {"parse": []}}
            else:
                escaped = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                payload = {"text": escaped}
            try:
                response = httpx.post(self._webhook_url, json=payload, timeout=10.0)
            except httpx.HTTPError as error:
                # The webhook URL is a credential, so it stays out of messages and tracebacks.
                raise DeliveryError(f"Alert webhook failed: {type(error).__name__}") from None
            if not response.is_success:
                raise DeliveryError(f"Alert webhook answered HTTP {response.status_code}")


def create_sink(settings: Settings) -> Sink:
    return LiveSink(settings) if settings.mode == "live" else LocalSink(settings.output_dir)


def _messages(alerts: Sequence[DiffAlert]) -> list[str]:
    """Pack alert lines into as few messages as the length limit allows."""
    messages: list[str] = []
    for alert in alerts:
        line = f"{describe_alert(alert)}\n{alert.product_url}"[:MESSAGE_LIMIT]
        if messages and len(messages[-1]) + len(line) + 1 <= MESSAGE_LIMIT:
            messages[-1] += f"\n{line}"
        else:
            messages.append(line)
    return messages


def _sheet_value(cell: Cell) -> str | int | float:
    if cell is None:
        return ""
    if isinstance(cell, datetime):
        return cell.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
    return float(cell) if isinstance(cell, Decimal) else cell


# Workbook styling

_INK = "16211B"
_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", start_color="17513B")
_BODY_FONT = Font(name="Calibri", size=11, color=_INK)
_ROW_RULE = Border(bottom=Side(style="thin", color="D5DDD8"))
_GOOD = Font(name="Calibri", size=11, bold=True, color="17513B")
_BAD = Font(name="Calibri", size=11, bold=True, color="9C3414")
_EMPHASIS = {
    "Out of stock": _BAD,
    "OUT_OF_STOCK": _BAD,
    "BACK_IN_STOCK": _GOOD,
    "PRICE_DROP": _GOOD,
    "success": _GOOD,
    "failed": _BAD,
    "blocked": _BAD,
}
_EMPHASIS_COLUMNS = {"Stock", "Change", "Status"}


def _write_sheet(sheet: Worksheet, tab: Tab) -> None:
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A2"
    sheet.row_dimensions[1].height = 24

    for column, (header, width) in enumerate(tab.columns, start=1):
        cell = sheet.cell(row=1, column=column, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        numeric = any(isinstance(row[column - 1], (int, float, Decimal)) for row in tab.rows)
        cell.alignment = Alignment(horizontal="right" if numeric else "left", vertical="center")
        sheet.column_dimensions[get_column_letter(column)].width = width

    for row_number, row in enumerate(tab.rows, start=2):
        for column, value in enumerate(row, start=1):
            header = tab.columns[column - 1][0]
            cell = sheet.cell(row=row_number, column=column)
            if isinstance(value, datetime):
                cell.value = value.astimezone(UTC).replace(tzinfo=None, microsecond=0)
                cell.number_format = "yyyy-mm-dd hh:mm:ss"
                cell.alignment = Alignment(horizontal="left")
            elif isinstance(value, str):
                cell.value = value
                cell.data_type = "s"  # Scraped text that starts with "=" stays text.
            else:
                cell.value = value
                if isinstance(value, Decimal):
                    cell.number_format = "#,##0.00"
            emphasized = header in _EMPHASIS_COLUMNS
            cell.font = _EMPHASIS.get(value, _BODY_FONT) if emphasized else _BODY_FONT
            cell.border = _ROW_RULE

    last_column = get_column_letter(len(tab.columns))
    sheet.auto_filter.ref = f"A1:{last_column}{max(len(tab.rows) + 1, 2)}"
