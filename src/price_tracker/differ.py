"""Compares a crawl with the last known state and keeps only the changes that matter."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from decimal import Decimal

from price_tracker.schemas import DiffAlert, ProductSnapshot


def diff_catalog(
    previous: Mapping[str, ProductSnapshot],
    current: Iterable[ProductSnapshot],
    *,
    threshold_pct: Decimal,
    run_id: str,
    detected_at: datetime,
) -> list[DiffAlert]:
    """Return an alert for each price drop of at least `threshold_pct` and each stock flip.

    Products seen for the first time, price rises and small drops produce nothing.
    """
    alerts: list[DiffAlert] = []
    for new in current:
        old = previous.get(new.sku)
        if old is None:
            continue
        shared = {
            "run_id": run_id,
            "detected_at": detected_at,
            "sku": new.sku,
            "title": new.title,
            "currency": new.currency,
            "old_price": old.price,
            "new_price": new.price,
            "product_url": new.product_url,
        }
        drop_pct = (old.price - new.price) / old.price * 100
        if new.currency == old.currency and drop_pct >= threshold_pct:
            alerts.append(
                DiffAlert(
                    alert_type="price_drop",
                    change="PRICE_DROP",
                    drop_pct=round(drop_pct, 2),
                    **shared,
                )
            )
        if new.in_stock != old.in_stock:
            alerts.append(
                DiffAlert(
                    alert_type="stock_flip",
                    change="BACK_IN_STOCK" if new.in_stock else "OUT_OF_STOCK",
                    **shared,
                )
            )
    return alerts
