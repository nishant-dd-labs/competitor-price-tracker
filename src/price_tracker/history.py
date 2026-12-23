"""SQLite history: every snapshot, alert and run."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Self

from price_tracker.schemas import DiffAlert, ProductSnapshot, RunSummary

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs (run_id),
    source TEXT NOT NULL,
    sku TEXT NOT NULL,
    title TEXT NOT NULL,
    price TEXT NOT NULL,
    currency TEXT NOT NULL,
    in_stock INTEGER NOT NULL,
    product_url TEXT NOT NULL,
    scraped_at TEXT NOT NULL,
    UNIQUE (run_id, sku)
);
CREATE INDEX IF NOT EXISTS snapshots_by_product ON snapshots (source, sku, id);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs (run_id),
    source TEXT NOT NULL,
    payload TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0
);
"""


class History:
    """Reads and writes the history of one store. `source` keeps stores apart."""

    def __init__(self, path: Path, source: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)
        self._source = source

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._db.close()

    def record(
        self,
        summary: RunSummary,
        snapshots: Sequence[ProductSnapshot] = (),
        alerts: Sequence[DiffAlert] = (),
    ) -> None:
        """Store one run in a single transaction."""
        with self._db:
            self._db.execute(
                "INSERT INTO runs (run_id, source, status, payload) VALUES (?, ?, ?, ?)",
                (summary.run_id, self._source, summary.status, summary.model_dump_json()),
            )
            self._db.executemany(
                "INSERT INTO snapshots (run_id, source, sku, title, price, currency, in_stock,"
                " product_url, scraped_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        summary.run_id,
                        self._source,
                        item.sku,
                        item.title,
                        str(item.price),
                        item.currency,
                        item.in_stock,
                        str(item.product_url),
                        item.scraped_at.isoformat(),
                    )
                    for item in snapshots
                ],
            )
            self._db.executemany(
                "INSERT INTO alerts (run_id, source, payload) VALUES (?, ?, ?)",
                [(alert.run_id, self._source, alert.model_dump_json()) for alert in alerts],
            )

    def last_seen(self) -> dict[str, ProductSnapshot]:
        """The most recent snapshot of every SKU, including ones missing from the last run."""
        rows = self._db.execute(
            "SELECT * FROM snapshots WHERE id IN"
            " (SELECT MAX(id) FROM snapshots WHERE source = ? GROUP BY sku)",
            (self._source,),
        )
        return {row["sku"]: _to_snapshot(row) for row in rows}

    def latest_catalog(self) -> list[ProductSnapshot]:
        """The products found by the last successful run."""
        rows = self._db.execute(
            "SELECT * FROM snapshots WHERE run_id ="
            " (SELECT run_id FROM runs WHERE source = ? AND status = 'success'"
            " ORDER BY id DESC LIMIT 1) ORDER BY sku",
            (self._source,),
        )
        return [_to_snapshot(row) for row in rows]

    def runs(self) -> list[RunSummary]:
        """All runs, newest first."""
        rows = self._db.execute(
            "SELECT payload FROM runs WHERE source = ? ORDER BY id DESC", (self._source,)
        )
        return [RunSummary.model_validate_json(row["payload"]) for row in rows]

    def alerts(self) -> list[DiffAlert]:
        """All alerts, newest first."""
        rows = self._db.execute(
            "SELECT payload FROM alerts WHERE source = ? ORDER BY id DESC", (self._source,)
        )
        return [DiffAlert.model_validate_json(row["payload"]) for row in rows]

    def undelivered_alerts(self) -> list[tuple[int, DiffAlert]]:
        """Alerts that no channel has accepted yet, oldest first, with their row ids."""
        rows = self._db.execute(
            "SELECT id, payload FROM alerts WHERE source = ? AND delivered = 0 ORDER BY id",
            (self._source,),
        )
        return [(row["id"], DiffAlert.model_validate_json(row["payload"])) for row in rows]

    def mark_delivered(self, alert_ids: Sequence[int]) -> None:
        with self._db:
            self._db.executemany(
                "UPDATE alerts SET delivered = 1 WHERE id = ?", [(item,) for item in alert_ids]
            )


def _to_snapshot(row: sqlite3.Row) -> ProductSnapshot:
    return ProductSnapshot(
        sku=row["sku"],
        title=row["title"],
        price=Decimal(row["price"]),
        currency=row["currency"],
        in_stock=bool(row["in_stock"]),
        product_url=row["product_url"],
        scraped_at=datetime.fromisoformat(row["scraped_at"]),
    )
