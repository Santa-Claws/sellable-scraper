"""
sheets.py — Google Sheets integration

HOW GOOGLE SHEETS API WORKS:
    Google provides a REST API for reading/writing spreadsheets. We use the
    `gspread` library, which wraps that API in a friendly Python interface.

AUTHENTICATION — SERVICE ACCOUNTS:
    Instead of logging in as a human with OAuth, we use a "Service Account" —
    a bot identity created in Google Cloud Console. The credentials are stored
    in credentials.json (which you download from Google Cloud).

    When you share your Google Sheet with the service account's email address
    (looks like: scraper@your-project.iam.gserviceaccount.com), gspread can
    read and write that sheet just like a human editor would.

HOW WE WRITE ROWS:
    We append one row per model to the worksheet. Each row contains:
        [Model Name, URL, Description, License, Date Added]

    We use `append_row` which always adds to the next empty row at the bottom.
    This means the sheet grows over time as new trending models are discovered.

HEADER ROW:
    On the first run (when the sheet is empty), we write a header row first.
    We detect "empty sheet" by checking if there are any existing rows.
"""

import logging
from datetime import datetime, timezone

import gspread
from google.oauth2.service_account import Credentials

from scraper import PrintablesModel

logger = logging.getLogger(__name__)

# The OAuth scopes we need.
# "spreadsheets" allows reading and writing sheets.
# We don't request Drive access — least-privilege principle.
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
]

# Column headers written to row 1 on first run.
SHEET_HEADERS = ["Model Name", "URL", "Description", "License", "Date Added"]


def get_worksheet(credentials_path: str, sheet_id: str, tab_name: str) -> gspread.Worksheet:
    """
    Authenticate with Google and return the target worksheet object.

    This function creates a Service Account credential from your credentials.json
    and uses it to open the specified Google Sheet by ID, then selects the
    worksheet tab by name.

    Args:
        credentials_path: Path to your downloaded credentials.json file.
        sheet_id:         The long ID string from your Sheet's URL.
        tab_name:         The name of the worksheet tab (e.g. "Models").

    Returns:
        A gspread.Worksheet object — you can call .append_row() on it.

    Raises:
        FileNotFoundError:   If credentials.json doesn't exist at the given path.
        gspread.exceptions.SpreadsheetNotFound: If the sheet_id is wrong or the
            service account hasn't been given editor access to the sheet.
    """
    # Build credentials from the service account key file.
    # `scopes` restricts what this credential is allowed to do.
    creds = Credentials.from_service_account_file(credentials_path, scopes=SCOPES)

    # Authorize gspread with our credentials.
    client = gspread.authorize(creds)

    logger.debug(f"Authenticated with Google as service account.")

    # Open the spreadsheet by its ID (from the URL), then select the tab.
    spreadsheet = client.open_by_key(sheet_id)
    worksheet = spreadsheet.worksheet(tab_name)

    logger.debug(f"Opened sheet '{sheet_id}', tab '{tab_name}'.")
    return worksheet


def ensure_headers(worksheet: gspread.Worksheet) -> None:
    """
    Write the header row if the sheet is currently empty.

    We check if row 1 is empty. If it is, we write the column headers.
    This only needs to happen once (first run), but it's safe to call
    every time — subsequent calls will see the existing headers and skip.

    Args:
        worksheet: The gspread Worksheet to check and potentially write to.
    """
    # get_all_values() returns a list of rows; empty sheet = empty list.
    existing = worksheet.get_all_values()
    if not existing:
        worksheet.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")
        logger.info("Wrote header row to empty sheet.")


def append_model_row(worksheet: gspread.Worksheet, model: PrintablesModel) -> None:
    """
    Append a single model as a new row at the bottom of the sheet.

    The row format matches the SHEET_HEADERS order:
        [Model Name, URL, Description, License, Date Added]

    `value_input_option="USER_ENTERED"` tells Sheets to parse the values
    as if a user typed them — so URLs become clickable links automatically.

    Args:
        worksheet: The target gspread Worksheet.
        model:     A PrintablesModel instance to write.
    """
    # ISO date in UTC — unambiguous and sortable.
    date_added = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    row = [
        model.name,
        model.url,
        model.description,
        model.license,
        date_added,
    ]

    worksheet.append_row(row, value_input_option="USER_ENTERED")
    logger.debug(f"Appended row for model '{model.name}' ({model.model_id}).")


def append_models(
    credentials_path: str,
    sheet_id: str,
    tab_name: str,
    models: list[PrintablesModel],
) -> int:
    """
    Open the Google Sheet and append all given models as new rows.

    This is the main entry point for sheets.py. It handles authentication,
    header creation, and appending all models in one call.

    Args:
        credentials_path: Path to credentials.json.
        sheet_id:         Google Sheet ID from the URL.
        tab_name:         Worksheet tab name (e.g. "Models").
        models:           List of PrintablesModel objects to append.

    Returns:
        The number of rows successfully appended.
    """
    if not models:
        logger.info("No new models to append — skipping Google Sheets update.")
        return 0

    worksheet = get_worksheet(credentials_path, sheet_id, tab_name)
    ensure_headers(worksheet)

    count = 0
    for model in models:
        try:
            append_model_row(worksheet, model)
            count += 1
        except Exception as e:
            # Log and continue — one bad row shouldn't stop the rest.
            logger.error(f"Failed to append model '{model.name}': {e}")

    logger.info(f"Appended {count} new model(s) to Google Sheet.")
    return count
