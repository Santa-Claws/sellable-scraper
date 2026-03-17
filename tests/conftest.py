"""
conftest.py — Shared pytest fixtures

pytest automatically loads this file before running any tests.
Fixtures defined here are available to ALL test files in the tests/ directory
without needing to import them.

WHAT ARE FIXTURES?
    A fixture is a function that sets up some shared state (like a database
    connection or a fake model object) that multiple tests need. pytest
    injects fixtures by name — if a test function has a parameter named
    `sample_model`, pytest finds the `sample_model` fixture and calls it.

    The `tmp_path` fixture used below is built into pytest — it provides
    a temporary directory that's automatically cleaned up after each test.
"""

import sqlite3
import pytest

# Add src/ to the path so tests can import scraper, db, sheets directly.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from scraper import PrintablesModel


@pytest.fixture
def sample_model() -> PrintablesModel:
    """A valid, commercially-licensed model for use in tests."""
    return PrintablesModel(
        model_id="123456",
        name="Test Dragon Figurine",
        url="https://www.printables.com/model/123456-test-dragon-figurine",
        description="A cool dragon for your shelf.",
        license="CC BY",
    )


@pytest.fixture
def cc0_model() -> PrintablesModel:
    """A CC0 (Public Domain) model."""
    return PrintablesModel(
        model_id="999",
        name="Simple Box",
        url="https://www.printables.com/model/999-simple-box",
        description="Just a box.",
        license="CC0",
    )


@pytest.fixture
def tmp_db(tmp_path) -> sqlite3.Connection:
    """
    An initialized in-memory SQLite connection for testing.

    Uses a temporary file (not :memory:) because our db.py uses WAL mode,
    which requires a real file. `tmp_path` is a pytest built-in that provides
    a unique temporary directory per test.
    """
    import db

    db_path = str(tmp_path / "test.db")
    conn = db.get_connection(db_path)
    db.init_db(conn)
    yield conn
    conn.close()
