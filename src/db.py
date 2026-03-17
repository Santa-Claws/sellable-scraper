"""
db.py — SQLite deduplication database

WHY THIS EXISTS:
    The scraper runs on a schedule (e.g. every 24 hours). Without tracking
    which models we've already added, the same model would be appended to
    the Google Sheet on every single run. This module maintains a local
    SQLite database that records every model ID we've ever written to the
    Sheet. Before appending a model, we check here first.

HOW SQLITE WORKS:
    SQLite is a file-based database — the entire database lives in a single
    .db file on disk. There's no server to run, no credentials to manage.
    Python has sqlite3 built-in, so no extra packages are needed.
    It's fast, reliable, and can easily handle millions of rows for this use case.

THE TABLE STRUCTURE:
    seen_models
    ├── model_id  TEXT  PRIMARY KEY   ← the unique ID from Printables
    └── added_at  TEXT                ← ISO timestamp when we added it
"""

import sqlite3
import logging
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


def get_connection(db_path: str) -> sqlite3.Connection:
    """
    Open (or create) a SQLite database connection at the given path.

    SQLite creates the file automatically if it doesn't exist, so this
    function is safe to call on first run. We enable WAL (Write-Ahead Log)
    mode which is more robust against corruption if the container crashes
    mid-write.

    Args:
        db_path: Absolute or relative path to the .db file.

    Returns:
        An open sqlite3.Connection object. The caller is responsible for
        closing it (or use it as a context manager: `with get_connection(...)`)
    """
    # Ensure the parent directory exists (e.g. /app/data/)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(db_path)

    # WAL mode: safer than the default journal mode for long-running processes.
    # It allows reads and writes to happen concurrently without full table locks.
    conn.execute("PRAGMA journal_mode=WAL")

    logger.debug(f"Opened SQLite connection to {db_path}")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """
    Create the seen_models table if it doesn't already exist.

    Safe to call every time the app starts — IF NOT EXISTS means it won't
    wipe your data if the table is already there.

    Args:
        conn: An open SQLite connection (from get_connection).
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS seen_models (
            model_id  TEXT PRIMARY KEY,
            added_at  TEXT NOT NULL
        )
    """)
    conn.commit()
    logger.debug("Database initialized (table exists or was created).")


def is_seen(conn: sqlite3.Connection, model_id: str) -> bool:
    """
    Check whether a model ID has already been added to the Google Sheet.

    Args:
        conn:     Open SQLite connection.
        model_id: The Printables model ID (e.g. "12345").

    Returns:
        True if we've seen this model before, False if it's new.
    """
    cursor = conn.execute(
        "SELECT 1 FROM seen_models WHERE model_id = ?",
        (model_id,),
    )
    return cursor.fetchone() is not None


def mark_seen(conn: sqlite3.Connection, model_id: str) -> None:
    """
    Record a model ID so future runs know to skip it.

    Uses INSERT OR IGNORE so that if the model was already marked (which
    shouldn't happen given the is_seen check, but just in case), it won't
    raise an error.

    Args:
        conn:     Open SQLite connection.
        model_id: The Printables model ID to record.
    """
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT OR IGNORE INTO seen_models (model_id, added_at) VALUES (?, ?)",
        (model_id, now),
    )
    conn.commit()
    logger.debug(f"Marked model {model_id} as seen.")
