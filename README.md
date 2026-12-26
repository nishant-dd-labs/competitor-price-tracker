# Competitor Price Tracker

Checks a competitor's catalog every morning and tells you only what changed: which prices
fell by 5% or more, and which products sold out or came back.

It works on stores that build their pages with JavaScript, where simple scrapers see an
empty page. Results go to an Excel workbook, or to a Google Sheet with alerts in Slack or
Discord.

![Report with three tabs: alerts, catalog and run logs](docs/sheet_preview.png)

*Taken from the demo below: two alerts from 25 products. A third product got 2% cheaper,
which is under the threshold, so it raised no alert.*

## Try it in three commands

You need Python 3.11 or newer. A mock store with 25 products is included, so the demo
touches no real site.

```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt && playwright install chromium
python -m mock_store.server &
python -m price_tracker.cli --url http://127.0.0.1:8001
```

On Windows, activate with `.venv\Scripts\activate` and start the store in a second terminal.

The first run records a baseline. Now change some prices and run the tracker again:

```bash
curl -X POST http://127.0.0.1:8001/admin/mutate -H "Content-Type: application/json" -d '[{"sku":"SKU-001","price":130.24},{"sku":"SKU-002","price":62.72},{"sku":"SKU-003","in_stock":false}]'
python -m price_tracker.cli --url http://127.0.0.1:8001
```

```text
Alerts: 2
  Price drop: SKU-001 No. 4 Smoothing Plane, 148.00 to 130.24 USD (-12.00%)
  Out of stock: SKU-003 Dovetail Saw, 15 tpi, 119.00 USD
```

Open `output/price_tracker.xlsx` for the report. New alerts are also added to
`output/alerts.jsonl`. To restore the original prices, run
`curl -X POST http://127.0.0.1:8001/admin/reset`.

## How it works

![The five steps of a run](docs/architecture.png)

| Step | Code | What it does |
| --- | --- | --- |
| 1 | `robots.py` | Reads the site's crawling rules before the browser opens |
| 2 | `scraper.py` | Opens each page in headless Chromium and clicks through to the last one |
| 3 | `schemas.py` | Rejects and logs rows with a missing name, a zero price or an unknown stock label |
| 4 | `differ.py`, `history.py` | Compares each product with the last time it was seen |
| 5 | `sinks.py` | Updates the report, then sends new alerts |

The diagram source is [docs/architecture.mmd](docs/architecture.mmd).

## Why you can trust the alerts

- **Small changes stay quiet.** A price drop counts only at 5% or more. You can change the
  threshold. Price rises and newly listed products appear in the catalog without an alert.
- **Half a crawl is never compared.** If a page still fails after three attempts, the run is
  logged as failed and yesterday's data stays in place. Missing pages cannot look like
  sold-out products.
- **Repeated products count once.** Stores often show the same item on two pages when a
  listing shifts during a crawl.
- **An outage delays alerts but does not lose them.** If Slack is down, the alerts wait and
  go out with the next run.

Each price is compared with the previous run. A price that slips by 2% a day will therefore
not raise an alert, but every price is kept in the history.

## Crawling responsibly

- The tracker obeys `robots.txt`. If the file forbids the page or cannot be read, nothing is
  crawled.
- It identifies itself by name in every request (`USER_AGENT`).
- It waits 0.5 to 1.5 seconds between pages, or longer if the site asks for it.
- It reads public product listings only. It does not log in or work around blocks.

Check the store's terms of use before you track it.

## Going live

**1. Match the store's layout.** Every store is built differently. Set `STORE_LAYOUT` to `demo`,
`woocommerce` or `books`. For any other store, add an entry with its CSS selectors and stock
wording to `LAYOUTS` in `scraper.py`, and its name to `store_layout` in `config.py`. Prices are
read in the `$1,249.00` format, in dollars, euros or pounds.

**2. Set up the Google Sheet.** Create a Google Cloud service account with the Sheets and Drive
APIs enabled and download its JSON key. Share your sheet with the service account's address as
an editor.

**3. Create a webhook** in Slack or Discord for the channel that should get the alerts.

**4. Add the settings to GitHub**, under *Settings > Secrets and variables > Actions*:

| Name | Kind | Value |
| --- | --- | --- |
| `TARGET_URL` | Variable | Catalog page to track. Setting this turns on the daily run. |
| `STORE_LAYOUT` | Variable | How the store builds its pages: `demo`, `woocommerce` or `books`. Default `demo`. |
| `DROP_THRESHOLD_PCT` | Variable, optional | Smallest price drop that raises an alert. Default `5.0`. |
| `SHEET_ID` | Secret | The long ID in the sheet's address |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Secret | Full contents of the JSON key |
| `ALERT_WEBHOOK_URL` | Secret | Slack or Discord webhook address |

The [workflow](.github/workflows/daily_scrape.yml) runs every day at 06:00 UTC, and you can
start it by hand from the Actions tab. If `TARGET_URL` is not set, a manual run crawls the
mock store instead. Each run saves its output as a download for 30 days.

The price history is kept in the GitHub Actions cache. GitHub deletes a cache that has not been
used for 7 days, and the next run then records a new baseline. If you need permanent history,
run the tracker on a server, where it stays in `data/history.db`.

To run live mode on your own machine, copy `.env.example` to `.env`, set `MODE=live` and fill
in the live settings.

## Run on real services

On 26 December 2026 it tracked a WooCommerce shop I set up for the test, with a real Google
Sheet and Slack: a 12% price drop and a sold-out product raised 2 alerts from 25 products,
and a 2% change raised none. It also read all 1,000 products of books.toscrape.com, a public
practice site, in about four minutes. It has not tracked a real competitor yet.

## Tests

```bash
pytest -v
```

Five end-to-end tests run real Chromium against the mock store. They cover pagination and
duplicates, unchanged catalogs, price and stock alerts, `robots.txt`, and the workbook.
