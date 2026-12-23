"""One tracking run: crawl, compare, record, deliver."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import Error as PlaywrightError

from price_tracker.config import Settings
from price_tracker.differ import diff_catalog
from price_tracker.history import History
from price_tracker.robots import RobotsDisallowedError, RobotsUnavailableError
from price_tracker.schemas import DiffAlert, RunSummary
from price_tracker.scraper import CatalogScraper, CrawlError, CrawlResult
from price_tracker.sinks import DeliveryError, Report, create_sink


@dataclass
class RunOutcome:
    """What happened, for the command line and the tests."""

    summary: RunSummary
    alerts: list[DiffAlert] = field(default_factory=list)
    report_location: str | None = None
    delivery_errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.summary.status == "success" and not self.delivery_errors


def run_once(settings: Settings) -> RunOutcome:
    """Run the whole pipeline once. Failed and blocked runs are logged too."""
    target = str(settings.target_url)
    started_at = datetime.now(UTC)
    run_id = f"{started_at:%Y%m%dT%H%M%SZ}-{uuid4().hex[:6]}"
    crawl = CrawlResult()
    alerts: list[DiffAlert] = []
    status, error = "success", None

    with History(settings.database_path, source=urlsplit(target).netloc) as history:
        try:
            crawl = CatalogScraper(settings).crawl()
        except RobotsDisallowedError as reason:
            status, error = "blocked", str(reason)
        except (CrawlError, RobotsUnavailableError, PlaywrightError) as reason:
            status, error = "failed", str(reason).splitlines()[0]
        else:
            alerts = diff_catalog(
                history.last_seen(),
                crawl.products,
                threshold_pct=settings.drop_threshold_pct,
                run_id=run_id,
                detected_at=datetime.now(UTC),
            )

        summary = RunSummary(
            run_id=run_id,
            status=status,
            target_url=settings.target_url,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            pages_crawled=crawl.pages_crawled,
            rows_seen=crawl.rows_seen,
            unique_products=len(crawl.products),
            duplicates_skipped=crawl.duplicates_skipped,
            rows_rejected=crawl.rows_rejected,
            price_drops=sum(alert.alert_type == "price_drop" for alert in alerts),
            stock_flips=sum(alert.alert_type == "stock_flip" for alert in alerts),
            error=error,
        )
        history.record(summary, crawl.products, alerts)

        outcome = RunOutcome(summary=summary, alerts=alerts)
        _deliver(settings, history, outcome)
    return outcome


def _deliver(settings: Settings, history: History, outcome: RunOutcome) -> None:
    """Update the workbook and send alerts. One failing does not stop the other.

    Alerts stay queued in the history until a channel accepts them, so an outage
    delays an alert to the next run instead of losing it.
    """
    sink = create_sink(settings)
    report = Report(history.latest_catalog(), history.alerts(), history.runs())
    try:
        outcome.report_location = sink.publish(report)
    except DeliveryError as error:
        outcome.delivery_errors.append(str(error))

    queued = history.undelivered_alerts()
    if queued:
        try:
            sink.send([alert for _, alert in queued])
            history.mark_delivered([alert_id for alert_id, _ in queued])
        except DeliveryError as error:
            outcome.delivery_errors.append(str(error))
