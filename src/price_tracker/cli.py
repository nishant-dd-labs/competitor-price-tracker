"""Command line entry point: `python -m price_tracker.cli --url http://127.0.0.1:8001`."""

import argparse
import logging
import sys
from pathlib import Path

from pydantic import ValidationError

from price_tracker.config import Settings
from price_tracker.pipeline import RunOutcome, run_once
from price_tracker.sinks import describe_alert

EXIT_OK, EXIT_RUN_FAILED, EXIT_BAD_CONFIG = 0, 1, 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m price_tracker.cli",
        description="Crawl a catalog once and report price drops and stock changes.",
        epilog="All other settings come from the environment or .env. See .env.example.",
    )
    parser.add_argument("--url", help="catalog page to crawl (default: TARGET_URL)")
    parser.add_argument("--verbose", action="store_true", help="show every crawl step")
    args = parser.parse_args(argv)

    try:
        settings = Settings(**({"target_url": args.url} if args.url else {}))
    except ValidationError as error:
        for item in error.errors():
            name = "_".join(str(part) for part in item["loc"]).upper()
            message = item["msg"].removeprefix("Value error, ")
            print("Configuration error:", f"{name}: {message}" if name else message, file=sys.stderr)
        return EXIT_BAD_CONFIG

    _set_up_logging(settings.output_dir, args.verbose)
    outcome = run_once(settings)
    _print_outcome(outcome)
    return EXIT_OK if outcome.ok else EXIT_RUN_FAILED


def _set_up_logging(output_dir: Path, verbose: bool) -> None:
    """Send full detail to output/run.log and warnings (or everything) to the terminal."""
    output_dir.mkdir(parents=True, exist_ok=True)
    console = logging.StreamHandler()
    console.setLevel(logging.INFO if verbose else logging.WARNING)
    logfile = logging.FileHandler(output_dir / "run.log", encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[console, logfile],
    )
    # httpx logs full request URLs, and the webhook URL is a credential.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _print_outcome(outcome: RunOutcome) -> None:
    run = outcome.summary
    seconds = (run.finished_at - run.started_at).total_seconds()
    if run.status == "success":
        print(
            f"Products: {run.unique_products} (pages: {run.pages_crawled}, duplicates skipped:"
            f" {run.duplicates_skipped}, rows rejected: {run.rows_rejected}, {seconds:.1f}s)"
        )
        print(f"Alerts: {len(outcome.alerts)}")
        for alert in outcome.alerts:
            print(f"  {describe_alert(alert)}")
    else:
        print(f"Run {run.status}: {run.error}", file=sys.stderr)
    if outcome.report_location:
        print(f"Report: {outcome.report_location}")
    for error in outcome.delivery_errors:
        print(f"Delivery problem: {error}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
