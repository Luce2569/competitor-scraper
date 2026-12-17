# Competitive Edge

Tracks competitors' product ranges at Australian online retailers (Kmart, Bonds, Big W at launch), so small design companies can stop keeping a competitor spreadsheet. Product requirements: [docs/PRD.md](docs/PRD.md).

This repo holds the **Phase 1 scraper pilot**: the data model, polite scraping, range discovery, daily runs with quality checks and alerts, CSV import and Excel export, all driven from the command line. The web dashboard, email digests and the AI scrape monitor come next.

## Setup

```sh
python -m venv .venv
.venv/Scripts/activate        # Windows; use .venv/bin/activate on macOS/Linux
pip install -e ".[dev]"
pytest
```

The tool uses SQLite (`competitive_edge.db`) by default. To use Postgres instead, set `DATABASE_URL`.

## Usage

```sh
ce init-db
ce account create "Acme Socks" --admin founder@acme.example
ce account invite "Acme Socks" designer@acme.example

# Watch a competitor's whole range in a sub-category (a category page)
ce watch-range --account "Acme Socks" --competitor Bonds --category socks https://www.bonds.com.au/<category>

# Or track single products, or import them from an existing spreadsheet saved as CSV
ce track --account "Acme Socks" --competitor Bonds <product url> [<product url> ...]
ce import-csv --account "Acme Socks" competitors.csv     # needs a URL column; brand/category optional

ce retailers                 # retailers and their legal review status
ce robots-check              # discovery week: what each retailer's robots.txt allows
ce run                       # scrape every enabled retailer now (schedule this nightly)
ce products --account "Acme Socks"
ce history  --account "Acme Socks" <product url>
ce failures --account "Acme Socks"
ce export   --account "Acme Socks" --out exports/acme.xlsx   # or .csv
```

## Dashboard

```sh
ce --db sqlite:///pilot.db web      # then open http://127.0.0.1:8050
```

- **Overview:** this week's launches, price drops, promotions and drops, plus price per item by style
- **Products:** filter, sort and download to Excel or CSV
- **Product detail:** price history chart and every reading
- **Labels:** review and correct the standard labels (see below)
- **Data health:** every scrape run, failing products, what's being watched and how products were labelled

There is no sign-in yet, so it listens on this computer only (127.0.0.1). Product images are linked from the retailer, never copied.

### Correcting labels

Open **Labels** in the dashboard, or **Correct labels** on any product, to fix a product's department, category, style, pack size, colour family or fibre.
- Corrections can apply to every colourway of the same product.
- They're saved as "manual" labels, which no labeller ever overwrites.
- They're logged in `label_correction`; once Claude labelling is on, recent corrections become its worked examples. That's how the labeller learns, with no model to retrain.
- A product that no longer fits a range leaves it quietly. One that now fits joins on the next run.
- Labels describe the public product, so a correction applies wherever that listing is tracked.

The Labels page's "Near your ranges" view also lists products that appear on your ranges' category pages but were labelled out of the range. Those are the mistakes that hide products, so it's the first place to look.

## Nightly runs

[scripts/nightly.cmd](scripts/nightly.cmd) scrapes every enabled retailer into `pilot.db` and logs to `logs/run-YYYY-MM-DD.log`. On this computer it's registered in Windows Task Scheduler as **Competitive Edge nightly scrape**: daily at 3:00 AM New Zealand time (1 AM Sydney), catching up after sleep. It only runs while the computer is on. A hosted scheduler replaces it before customers rely on it.

```powershell
Start-ScheduledTask -TaskName "Competitive Edge nightly scrape"      # run now
Get-ScheduledTaskInfo -TaskName "Competitive Edge nightly scrape"    # last/next run
Unregister-ScheduledTask -TaskName "Competitive Edge nightly scrape" # remove
```

## How it works

| Piece | File | Notes |
|---|---|---|
| Data model | [models.py](src/competitive_edge/models.py) | Every row is scoped to an account. Observations are append-only. |
| Retailer config | [retailers/*.yaml](retailers/) | Selectors, URL patterns, rate limits and legal review status live in config, not code. |
| Fetching | [fetcher.py](src/competitive_edge/scraper/fetcher.py) | Honest User-Agent, robots.txt and Crawl-delay obeyed, about 1 request per 5 s per site, retries with back-off. A 401/403 or CAPTCHA page counts as a block and stops the run; the crawler never works around it. |
| Extraction | [extract.py](src/competitive_edge/scraper/extract.py) | schema.org JSON-LD first, then configured CSS selectors fill any missing fields. |
| Discovery | [discovery.py](src/competitive_edge/scraper/discovery.py) | Finds products on category pages. If a range comes back empty, no products are marked removed. |
| Quality | [quality.py](src/competitive_edge/scraper/quality.py) | Zero prices are rejected. Moves over 50% are quarantined, kept out of the dashboard and alerts. |
| Run | [runner.py](src/competitive_edge/scraper/runner.py) | A URL tracked by several accounts is fetched once. After 3 failed runs a product is flagged for review. Under 90% success the run is marked `degraded`. Raw snippets are purged after 30 days. |
| Alerts | [alerts.py](src/competitive_edge/alerts.py) | Launches, removals, price drops, promotions, out of stock and back in stock. |

## Turning on a retailer

All three launch retailers start with `enabled: false`. Before turning one on:

1. Read its terms of use, run `ce robots-check <key>`, and record both under `legal_review` in `retailers/<key>.yaml`.
2. Confirm its real product URL shape in `product_url_pattern` (the current patterns are guesses).
3. Fetch a few real product pages, check what the JSON-LD covers, and add `selectors` for the fields it leaves out.
4. Set `enabled: true`.

## Large ranges

Some retailers show only the first page of a category to crawlers. Bonds lists 24 products per page and its robots.txt forbids the `?p=2` page links. When a category page reports more products than it lists, the run notes say the range is "only partly visible". For that range:

- products that drop off the page are **not** marked removed (a product is removed only when its own page returns "not found")
- products newly on the page do **not** fire launch alerts, because they may have just moved up the list

The better option is a **labelled range**. It reads the retailer's product sitemap (published for crawlers, one request) and keeps every product whose standard labels match:

```sh
ce watch-labelled --account "Acme Socks" --competitor Bonds --retailer bonds \
   --name "Women's socks" --department womens --category socks
```

This sees the whole range, so launches and removals are reliable. Bonds' sitemap still lists some discontinued products whose pages return "not found"; these are removed once, without alerts, and are not added back.

## Standard labels

Every listing gets the same labels, so ranges compare across brands: department, category, style, pack size, colour family and main fibre (see [taxonomy.py](src/competitive_edge/taxonomy.py)). The product table and export also show **price per item** (price ÷ pack size).

- **With an API key** (`ANTHROPIC_API_KEY`), Claude labels listings in batches using structured output, so labels always fit the taxonomy ([labelling.py](src/competitive_edge/labelling.py)). Model: `claude-opus-5-5`; override with `CE_LABEL_MODEL`.
- **Without one**, keyword rules are used. Listings labelled by rules are relabelled by Claude once a key is set.
- A listing is labelled once, and again only when its name, colours, materials or the taxonomy change. Labels are shared across accounts.
- Spot-check labels with `ce labels --category socks`.
- Set `CE_LABELLER=rules` to force the rules (the tests do this).
