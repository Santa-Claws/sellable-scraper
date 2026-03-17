"""
test_db.py — Tests for db.py (SQLite deduplication)

These tests use the `tmp_db` fixture from conftest.py, which provides a
fresh, initialized SQLite database in a temporary directory for each test.
No real /app/data/ directory is touched.
"""

import db


class TestIsSeenAndMarkSeen:
    """Tests for the core dedup workflow."""

    def test_new_model_is_not_seen(self, tmp_db):
        """A model that was never added should not appear as seen."""
        assert not db.is_seen(tmp_db, "abc123")

    def test_model_is_seen_after_marking(self, tmp_db):
        """After mark_seen, is_seen should return True."""
        db.mark_seen(tmp_db, "abc123")
        assert db.is_seen(tmp_db, "abc123")

    def test_different_ids_are_independent(self, tmp_db):
        """Marking one model seen should not affect others."""
        db.mark_seen(tmp_db, "model-1")
        assert db.is_seen(tmp_db, "model-1")
        assert not db.is_seen(tmp_db, "model-2")

    def test_mark_seen_twice_does_not_raise(self, tmp_db):
        """
        INSERT OR IGNORE means marking the same ID twice is harmless.
        This guards against race conditions or accidental double-calls.
        """
        db.mark_seen(tmp_db, "duplicate-id")
        db.mark_seen(tmp_db, "duplicate-id")  # should not raise
        assert db.is_seen(tmp_db, "duplicate-id")

    def test_mark_seen_multiple_models(self, tmp_db):
        """Marking several models should work correctly for each."""
        ids = ["model-a", "model-b", "model-c"]
        for mid in ids:
            db.mark_seen(tmp_db, mid)
        for mid in ids:
            assert db.is_seen(tmp_db, mid)

    def test_unseen_model_after_multiple_marks(self, tmp_db):
        """A model never marked should still not be seen after others are marked."""
        db.mark_seen(tmp_db, "seen-model")
        assert not db.is_seen(tmp_db, "never-added")


class TestInitDb:
    """Tests for database initialization."""

    def test_init_db_is_idempotent(self, tmp_db):
        """
        Calling init_db multiple times (e.g. on restart) should not wipe data
        or raise an error. The CREATE TABLE IF NOT EXISTS handles this.
        """
        db.mark_seen(tmp_db, "persist-me")
        db.init_db(tmp_db)  # call again
        assert db.is_seen(tmp_db, "persist-me")
