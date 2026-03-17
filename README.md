# sellable-scraper

Automatically scrapes [Printables.com](https://www.printables.com) for trending 3D models that are commercially licensable, and appends new discoveries to a Google Sheet.

Designed for a 3D printing business to identify sellable models on a recurring schedule without manual browsing.

---

## What It Does

Every 24 hours (configurable), the scraper:

1. **Fetches** the top 100 trending models from the past 30 days via Printables' GraphQL API
2. **Filters** for models with commercially-friendly licenses (CC0, CC BY, CC BY-ND)
3. **Deduplicates** against a local SQLite database so the same model is never added twice
4. **Appends** new models to your Google Sheet with: Name, URL, Description, License, Date Added

---

## Google Sheet Output

Your sheet will look like this:

| Model Name | URL | Description | License | Date Added |
|---|---|---|---|---|
| Dragon Egg | https://www.printables.com/model/111-... | Beautiful dragon egg for display | CC0 | 2026-03-17 |
| Miniature Knight | https://www.printables.com/model/333-... | Detailed knight for tabletop gaming | CC BY | 2026-03-17 |

New rows are appended at the bottom on each run. Existing rows are never modified.

---

## License Filter Logic

Printables uses Creative Commons (CC) licenses. We allow only licenses that let you sell physical prints commercially:

| License | Allowed? | Notes |
|---|---|---|
| **CC0** (Public Domain) | ✅ Yes | No restrictions whatsoever |
| **CC BY** (Attribution) | ✅ Yes | Must credit the original creator |
| **CC BY-ND** (No Derivatives) | ✅ Yes | Can sell prints; cannot modify/remix the STL |
| CC BY-SA (ShareAlike) | ❌ No | Derivatives must use same license — too restrictive |
| CC BY-NC (NonCommercial) | ❌ No | Explicitly prohibits selling |
| CC BY-NC-SA | ❌ No | NonCommercial + ShareAlike |
| CC BY-NC-ND | ❌ No | NonCommercial + No Derivatives |

The filter checks both the machine-readable `disallowCommercialUse` API flag **and** the license name allowlist. If the Printables API changes its flag, our name check is a second line of defense.

> **Always verify the license yourself before selling.** Licensing terms are ultimately between you and the model creator. This tool helps you find candidates — it doesn't substitute for legal due diligence.

---

## Tools Used — Explained

### Python 3.12
The programming language for the scraper. Python is chosen for its strong ecosystem of HTTP and Google API libraries, readable syntax, and reliability for long-running background tasks.

### httpx
A modern HTTP client library (like `requests`, but more actively maintained). We use it to POST GraphQL queries to `api.printables.com/graphql/`. Why httpx instead of requests?
- Built-in timeout support (prevents hanging forever on slow responses)
- Better connection pooling
- Actively maintained as of 2024+

### tenacity
A retry library. Network requests can fail temporarily — Printables might be slow, a connection might drop. Tenacity decorates our HTTP function with `@retry` and automatically:
- Waits 2 seconds after the first failure, 4 after the second, 8 after the third (exponential backoff)
- Gives up after 3 total attempts
- Logs a warning before each retry

This makes the scraper resilient to transient network issues without any manual retry loops.

### gspread + google-auth
`gspread` is a Python wrapper around the Google Sheets API v4. Instead of making raw HTTP requests to Google's REST API yourself, gspread provides simple calls like `worksheet.append_row(["data", "here"])`.

`google-auth` handles authentication using your Service Account credentials file (credentials.json). It automatically refreshes auth tokens so the scraper can run for years without re-authenticating.

### SQLite (sqlite3)
A file-based database built into Python — no server, no setup. The scraper uses it to remember which model IDs it has already written to the Sheet. Without this, every run would add the same 30-day trending models to the Sheet over and over.

The database is a single file (`data/seen.db`) that persists between container restarts via a Docker volume mount.

### schedule
A simple Python scheduling library. Instead of cron expressions, you write:
```python
schedule.every(24).hours.do(my_function)
```
The main loop calls `schedule.run_pending()` every 60 seconds and runs any overdue jobs. This keeps all the scheduling logic inside Python, with no cron daemon needed.

### python-dotenv
Loads your `.env` file into environment variables at startup. This keeps your credentials (Sheet ID, etc.) out of the source code and out of version control.

### Docker + docker-compose
**Docker** packages the scraper and all its dependencies into a container — a lightweight, isolated box that runs identically on any machine. You don't need to install Python or any packages locally.

**docker-compose** adds a layer on top of Docker that:
- Builds the container from the Dockerfile
- Mounts your local `credentials.json` and `data/` into the container
- Loads environment variables from `.env`
- Automatically restarts the container if it crashes (`restart: unless-stopped`)

### pytest + pytest-mock
**pytest** is the standard Python test runner. It discovers any file named `test_*.py`, runs functions named `test_*`, and reports pass/fail clearly.

**pytest-mock** provides the `mocker` fixture, which lets tests replace real functions (like `httpx.post` or `gspread.authorize`) with fake versions called Mocks. This means tests run without a real internet connection or Google account.

---

## Architecture

```
Docker Container
│
├── main.py              ← Entry point. Reads config, runs scheduler loop.
│     │
│     ├── scraper.py     ← POSTs to Printables GraphQL API, filters licenses.
│     │     └── httpx + tenacity (HTTP with retries)
│     │
│     ├── db.py          ← SQLite dedup: "have we seen this model before?"
│     │     └── sqlite3 (stdlib, no server needed)
│     │
│     └── sheets.py      ← Appends new model rows to Google Sheet.
│           └── gspread + google-auth
│
├── data/seen.db         ← Persisted via Docker volume mount
└── credentials.json     ← Mounted read-only from your local machine
```

---

## Setup

### 1. Google Cloud Setup (one-time)

You need a Google Service Account — a bot identity that can write to your Sheet.

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and create a new project (or use an existing one).
2. Enable the **Google Sheets API**: APIs & Services → Library → search "Google Sheets API" → Enable.
3. Create a Service Account: IAM & Admin → Service Accounts → Create Service Account.
   - Name it anything (e.g. `printables-scraper`)
   - No special roles needed at the project level
4. Create a key for the service account: click the account → Keys → Add Key → JSON → Download.
5. Save the downloaded file as **`credentials.json`** in this project directory.
6. **Share your Google Sheet** with the service account's email address (shown in the console, looks like `printables-scraper@your-project.iam.gserviceaccount.com`). Give it **Editor** access.

### 2. Configure Environment

```bash
cp .env.example .env
```

Edit `.env` and fill in:
```
GOOGLE_SHEET_ID=1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms
```

The Sheet ID is the long string in your Sheet's URL:
```
https://docs.google.com/spreadsheets/d/<SHEET_ID>/edit
```

### 3. Run with Docker

```bash
# First time (builds the image):
docker-compose up -d

# Watch logs:
docker-compose logs -f

# Stop:
docker-compose down

# Rebuild after code changes:
docker-compose up -d --build
```

### 4. Run Locally (without Docker)

```bash
pip install -r requirements.txt
cp .env.example .env  # fill in your values
# Set GOOGLE_CREDENTIALS_PATH=./credentials.json in .env
# Set DB_PATH=./data/seen.db in .env
python src/main.py
```

---

## Running Tests

```bash
pip install -r requirements.txt
pytest tests/ -v
```

Tests use no real network connections or Google credentials — everything is mocked. They should always pass without any setup.

---

## Configuration Reference

All settings go in your `.env` file. See `.env.example` for descriptions.

| Variable | Default | Description |
|---|---|---|
| `GOOGLE_SHEET_ID` | *(required)* | Your Google Sheet ID from the URL |
| `GOOGLE_SHEET_TAB` | `Models` | Worksheet tab name |
| `GOOGLE_CREDENTIALS_PATH` | `/app/credentials.json` | Path to credentials.json |
| `SCRAPE_LIMIT` | `100` | Models to fetch per run |
| `RUN_INTERVAL_HOURS` | `24` | Hours between scrape runs |
| `DB_PATH` | `/app/data/seen.db` | SQLite database file path |
| `LOG_LEVEL` | `INFO` | Verbosity: DEBUG, INFO, WARNING, ERROR |

---

## The Printables API

Printables doesn't have an official public API, but their web app communicates with an undocumented GraphQL endpoint at `https://api.printables.com/graphql/`. This endpoint:

- Works without authentication for public model data
- Has been used by the community since at least 2022
- Could change without notice (it's undocumented)

If the scraper suddenly stops returning results or throws errors about response structure, the API likely changed. Check the [Printables forum](https://forum.prusa3d.com/) or open an issue on this repo.

**Being a polite scraper:**
- We set a descriptive `User-Agent` header identifying this tool
- We only run once every 24 hours by default
- We use exponential backoff on failures instead of hammering the API
- We fetch only the fields we need (not the full model data or STLs)

---

## Troubleshooting

**No rows appearing in my Sheet**
- Check `docker-compose logs` for errors
- Confirm the sheet is shared with the service account email (Editor access)
- Confirm `GOOGLE_SHEET_ID` is correct
- Try `LOG_LEVEL=DEBUG` for more detail

**`SpreadsheetNotFound` error**
- The service account doesn't have access to your sheet
- Re-share the sheet with the service account email address

**`Unexpected API response structure` error**
- The Printables GraphQL API changed
- Open an issue — the query in `scraper.py` will need to be updated

**Container keeps restarting**
- Run `docker-compose logs` to see the error
- Most likely: missing `GOOGLE_SHEET_ID` in `.env`, or missing `credentials.json`

---

## Project Structure

```
sellable-scraper/
├── Dockerfile              Container definition
├── docker-compose.yml      Service configuration + volume mounts
├── requirements.txt        Pinned Python dependencies
├── .env.example            Template for your .env file
├── .gitignore              Excludes credentials.json, .env, data/*.db
├── CHANGELOG.md            Version history
├── src/
│   ├── main.py             Entry point: config, scheduler, orchestration
│   ├── scraper.py          GraphQL query + license filter logic
│   ├── sheets.py           Google Sheets append logic
│   └── db.py               SQLite dedup: track seen model IDs
├── tests/
│   ├── conftest.py         Shared pytest fixtures
│   ├── test_scraper.py     Tests for license filter + API parsing
│   ├── test_db.py          Tests for SQLite dedup
│   └── test_sheets.py      Tests for Google Sheets integration (mocked)
└── data/
    └── .gitkeep            Placeholder so git tracks the directory
```
