"""
main.py — Entry point and scheduler

HOW THIS WORKS:
    This script is the "engine" of the scraper. When the Docker container
    starts, it runs this file. The file:

      1. Reads configuration from environment variables (loaded from .env)
      2. Initializes the SQLite database for deduplication
      3. Runs one scrape immediately (so you get results right away)
      4. Schedules future scrapes every RUN_INTERVAL_HOURS hours
      5. Loops forever, sleeping between scheduled runs

THE SCHEDULER (schedule library):
    The `schedule` library lets you write human-readable schedules like:
        schedule.every(24).hours.do(run_scrape)
    It doesn't use cron syntax or system daemons — it's pure Python.
    The `schedule.run_pending()` call inside the loop checks if any
    scheduled jobs are due and runs them.

    Think of it like a to-do list that checks itself every minute.

CONFIGURATION:
    All settings come from environment variables. This is the 12-factor
    app pattern — configuration is separate from code, which makes the
    scraper easy to reconfigure without rebuilding the Docker image.

    Required env vars (set in .env):
        GOOGLE_SHEET_ID          — your Sheet's ID
    Optional (have defaults):
        GOOGLE_SHEET_TAB         — worksheet tab name (default: "Models")
        GOOGLE_CREDENTIALS_PATH  — path to credentials.json (default: /app/credentials.json)
        SCRAPE_LIMIT             — models per run (default: 100)
        RUN_INTERVAL_HOURS       — hours between runs (default: 24)
        DB_PATH                  — SQLite file path (default: /app/data/seen.db)
        LOG_LEVEL                — logging verbosity (default: INFO)
"""

import logging
import os
import sys
import time

import schedule
from dotenv import load_dotenv

import db
import scraper
import sheets

# ── Configuration ─────────────────────────────────────────────────────────────

# Load .env file if present. In Docker, env vars are injected directly,
# but load_dotenv() is harmless if .env doesn't exist (it just does nothing).
# This makes it easier to run the script locally without Docker too.
load_dotenv()


def get_config() -> dict:
    """
    Read and validate all configuration from environment variables.

    Returns a config dict with all settings. Exits the process with a clear
    error message if any required variable is missing.

    Returns:
        Dict with keys: sheet_id, tab_name, credentials_path, limit,
                        interval_hours, db_path, log_level
    """
    sheet_id = os.getenv("GOOGLE_SHEET_ID", "").strip()
    if not sheet_id:
        print(
            "ERROR: GOOGLE_SHEET_ID is not set.\n"
            "Copy .env.example to .env and fill in your Sheet ID.\n"
            "The Sheet ID is the long string in your Sheet's URL:\n"
            "  https://docs.google.com/spreadsheets/d/<SHEET_ID>/edit",
            file=sys.stderr,
        )
        sys.exit(1)

    return {
        "sheet_id": sheet_id,
        "tab_name": os.getenv("GOOGLE_SHEET_TAB", "Models"),
        "credentials_path": os.getenv("GOOGLE_CREDENTIALS_PATH", "/app/credentials.json"),
        "limit": int(os.getenv("SCRAPE_LIMIT", "100")),
        "interval_hours": int(os.getenv("RUN_INTERVAL_HOURS", "24")),
        "db_path": os.getenv("DB_PATH", "/app/data/seen.db"),
        "log_level": os.getenv("LOG_LEVEL", "INFO").upper(),
    }


def setup_logging(level: str) -> None:
    """
    Configure the Python logging system.

    We log to stdout (instead of a file) so that `docker-compose logs -f`
    shows everything in real time. Each log line includes the timestamp,
    severity level, module name, and message.

    Args:
        level: Logging level string (DEBUG, INFO, WARNING, ERROR).
    """
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )


# ── Main scrape job ────────────────────────────────────────────────────────────


def run_scrape(config: dict, conn) -> None:
    """
    Execute one full scrape cycle:
      1. Fetch trending commercial models from Printables
      2. Filter out models we've already added (dedup via SQLite)
      3. Append new models to Google Sheets
      4. Mark new models as seen in SQLite

    This function is designed to be idempotent — safe to run multiple times.
    On each run it only writes models that haven't been seen before.

    Args:
        config: Configuration dict from get_config().
        conn:   Open SQLite connection from db.get_connection().
    """
    logger = logging.getLogger(__name__)
    logger.info("─" * 60)
    logger.info("Starting scrape run...")

    # Step 1: Fetch trending models that pass the commercial license filter.
    try:
        models = scraper.fetch_trending_models(limit=config["limit"])
    except Exception as e:
        logger.error(f"Scrape failed — could not fetch models from Printables: {e}")
        logger.error("Will try again at the next scheduled interval.")
        return  # Don't crash the scheduler, just skip this run.

    if not models:
        logger.info("No commercially-licensed trending models found this run.")
        return

    # Step 2: Filter out models we've already added to the Sheet.
    new_models = [m for m in models if not db.is_seen(conn, m.model_id)]
    skipped = len(models) - len(new_models)

    logger.info(
        f"Dedup: {len(new_models)} new models to add, {skipped} already in Sheet."
    )

    if not new_models:
        logger.info("All models already in Sheet — nothing to do.")
        return

    # Step 3: Append new models to Google Sheets.
    try:
        added = sheets.append_models(
            credentials_path=config["credentials_path"],
            sheet_id=config["sheet_id"],
            tab_name=config["tab_name"],
            models=new_models,
        )
    except Exception as e:
        logger.error(f"Failed to write to Google Sheets: {e}")
        logger.error(
            "Models were NOT marked as seen — they'll be retried next run. "
            "Check your credentials.json and that the sheet is shared with the service account."
        )
        return

    # Step 4: Only mark models as seen AFTER successfully writing to Sheets.
    # This ensures that if the Sheets write fails, we retry next time.
    for model in new_models[:added]:
        db.mark_seen(conn, model.model_id)

    logger.info(f"Scrape run complete. {added} new model(s) added to Sheet.")


# ── Entry point ────────────────────────────────────────────────────────────────


def main() -> None:
    """
    Application entry point.

    Sets up configuration and logging, initializes the database, runs the
    first scrape immediately, then schedules future scrapes and loops.
    """
    config = get_config()
    setup_logging(config["log_level"])

    logger = logging.getLogger(__name__)
    logger.info("sellable-scraper starting up.")
    logger.info(f"Sheet ID: {config['sheet_id']}")
    logger.info(f"Tab: {config['tab_name']}")
    logger.info(f"Scrape limit: {config['limit']} models")
    logger.info(f"Run interval: every {config['interval_hours']} hour(s)")
    logger.info(f"Database: {config['db_path']}")

    # Open the SQLite connection once — reuse it across all runs.
    conn = db.get_connection(config["db_path"])
    db.init_db(conn)

    # Wrap run_scrape so we can pass config and conn without schedule needing them.
    def job():
        run_scrape(config, conn)

    # Run immediately on startup — don't wait the full interval before first results.
    job()

    # Schedule future runs.
    schedule.every(config["interval_hours"]).hours.do(job)
    logger.info(
        f"Scheduler running. Next scrape in {config['interval_hours']} hour(s). "
        f"Press Ctrl+C to stop."
    )

    # Main loop: check every 60 seconds if any scheduled jobs are due.
    # `schedule.run_pending()` is non-blocking — it returns immediately
    # if no jobs are ready. The `time.sleep(60)` prevents busy-waiting.
    try:
        while True:
            schedule.run_pending()
            time.sleep(60)
    except KeyboardInterrupt:
        logger.info("Shutting down gracefully.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
