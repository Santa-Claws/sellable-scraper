"""
test_sheets.py — Tests for sheets.py (Google Sheets integration)

We mock the gspread and google-auth libraries entirely — no real Google
account or sheet is needed to run these tests. This is standard practice
for testing code that talks to external services.

HOW THE MOCKS WORK:
    `mocker.patch("sheets.gspread.authorize")` replaces the real gspread.authorize
    function with a Mock object. Mock objects record every call made on them
    and let you configure what they return. We can then assert that our code
    called the right methods with the right arguments.

    MagicMock is a subclass of Mock that also supports magic methods like
    __len__, __iter__, etc. — useful for faking objects that might be iterated.
"""

from unittest.mock import MagicMock, patch, call
import pytest

import sheets
from scraper import PrintablesModel


@pytest.fixture
def mock_worksheet():
    """A fake gspread Worksheet object that records calls."""
    ws = MagicMock()
    # Simulate an empty sheet (no existing rows)
    ws.get_all_values.return_value = []
    return ws


@pytest.fixture
def mock_gspread(mocker, mock_worksheet):
    """
    Patch out gspread.authorize and Credentials so no real auth happens.
    Returns the fake worksheet so tests can inspect calls on it.
    """
    # Fake the Credentials class
    mocker.patch("sheets.Credentials.from_service_account_file")

    # Build a chain of mock returns: authorize() → client → open_by_key() → spreadsheet → worksheet()
    mock_client = MagicMock()
    mock_spreadsheet = MagicMock()
    mock_spreadsheet.worksheet.return_value = mock_worksheet
    mock_client.open_by_key.return_value = mock_spreadsheet
    mocker.patch("sheets.gspread.authorize", return_value=mock_client)

    return mock_worksheet


class TestEnsureHeaders:
    def test_writes_headers_to_empty_sheet(self, mock_gspread):
        """On an empty sheet, headers should be written exactly once."""
        mock_gspread.get_all_values.return_value = []

        sheets.ensure_headers(mock_gspread)

        mock_gspread.append_row.assert_called_once_with(
            sheets.SHEET_HEADERS, value_input_option="USER_ENTERED"
        )

    def test_skips_headers_if_sheet_has_data(self, mock_gspread):
        """If the sheet already has rows, don't write headers again."""
        mock_gspread.get_all_values.return_value = [
            ["Model Name", "URL", "Description", "License", "Date Added"],
            ["Some Model", "https://...", "desc", "CC0", "2024-01-01"],
        ]

        sheets.ensure_headers(mock_gspread)

        mock_gspread.append_row.assert_not_called()


class TestAppendModelRow:
    def test_appends_correct_columns(self, mock_gspread, sample_model):
        """The row written to Sheets must have exactly the right columns."""
        sheets.append_model_row(mock_gspread, sample_model)

        args, kwargs = mock_gspread.append_row.call_args
        row = args[0]

        assert row[0] == sample_model.name
        assert row[1] == sample_model.url
        assert row[2] == sample_model.description
        assert row[3] == sample_model.license
        # Date Added should be a YYYY-MM-DD string
        assert len(row[4]) == 10
        assert row[4][4] == "-" and row[4][7] == "-"

    def test_uses_user_entered_input_option(self, mock_gspread, sample_model):
        """USER_ENTERED makes URLs clickable in Sheets."""
        sheets.append_model_row(mock_gspread, sample_model)
        _, kwargs = mock_gspread.append_row.call_args
        assert kwargs.get("value_input_option") == "USER_ENTERED"


class TestAppendModels:
    def test_appends_all_models(self, mock_gspread, sample_model, cc0_model):
        """append_models should write one row per model."""
        result = sheets.append_models(
            credentials_path="/fake/credentials.json",
            sheet_id="fake-sheet-id",
            tab_name="Models",
            models=[sample_model, cc0_model],
        )

        # 2 models + 1 header row (empty sheet) = 3 append_row calls
        assert mock_gspread.append_row.call_count == 3
        assert result == 2

    def test_empty_model_list_returns_zero(self, mock_gspread):
        """If no models are passed, nothing should be written."""
        result = sheets.append_models(
            credentials_path="/fake/credentials.json",
            sheet_id="fake-sheet-id",
            tab_name="Models",
            models=[],
        )

        mock_gspread.append_row.assert_not_called()
        assert result == 0

    def test_continues_after_single_row_failure(self, mock_gspread, sample_model, cc0_model):
        """
        If one row fails to append (e.g. quota exceeded), the rest should still
        be attempted. We simulate this by making append_row raise on the second call.
        """
        # First call (header) succeeds, second (model 1) raises, third (model 2) succeeds
        mock_gspread.append_row.side_effect = [None, Exception("quota"), None]

        # Should not raise — errors are caught and logged
        result = sheets.append_models(
            credentials_path="/fake/credentials.json",
            sheet_id="fake-sheet-id",
            tab_name="Models",
            models=[sample_model, cc0_model],
        )

        # One model failed, one succeeded
        assert result == 1
