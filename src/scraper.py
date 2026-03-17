"""
scraper.py — Printables GraphQL query + commercial license filter

WHY GRAPHQL?
    Printables doesn't have an official public API. However, their web app
    communicates with an undocumented GraphQL endpoint at:
        https://api.printables.com/graphql/

    GraphQL is a query language where you ask for exactly the fields you need
    (unlike REST, where the server decides what you get back). We send a POST
    request with a JSON body containing our query string and variables.

    The endpoint works without authentication for public data. Since it's
    undocumented, it could change — but the core "prints" query has been
    stable in community usage since at least 2022.

WHAT IS 'TRENDING'?
    Printables computes a "trending" score internally based on recent likes,
    downloads, and makes. Requesting `ordering: "trending_30d"` gives models
    that have been trending over the past 30 days — a good signal for what's
    currently popular without being too volatile.

LICENSE FILTERING:
    Every model on Printables has a Creative Commons (CC) license. The key
    field is `license.disallowCommercialUse`. We also whitelist specific
    license names to match the user's preference:

        Allowed (commercially sellable):
          - CC0 (Public Domain) — no restrictions whatsoever
          - CC BY (Attribution) — must credit the creator
          - CC BY-ND (No Derivatives) — can sell prints, can't modify the STL

        Excluded:
          - CC BY-SA (ShareAlike) — derivatives must use same license
          - CC BY-NC-* (NonCommercial) — explicitly prohibits selling
          - Any license with disallowCommercialUse=true
"""

import logging
import httpx
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# The undocumented but community-proven Printables GraphQL endpoint.
GRAPHQL_URL = "https://api.printables.com/graphql/"

# License names (as returned by Printables) that count as commercially sellable.
# This list is intentionally explicit — if Printables adds a new license type,
# it won't accidentally be included until you review and add it here.
ALLOWED_LICENSE_NAMES: frozenset[str] = frozenset({
    "CC0",       # Creative Commons Zero — Public Domain
    "CC BY",     # Creative Commons Attribution
    "CC BY-ND",  # Creative Commons Attribution-NoDerivatives
})

# The GraphQL query we send to Printables.
# `$limit` is a variable injected at query time (see `fetch_trending_models`).
# Fields requested: id, name, slug, summary, license info.
# We intentionally request only what we need — no STL links, no images.
TRENDING_QUERY = """
query TrendingModels($limit: Int!) {
  prints(limit: $limit, ordering: "trending_30d") {
    items {
      id
      name
      slug
      summary
      license {
        name
        disallowCommercialUse
      }
    }
  }
}
"""


@dataclass
class PrintablesModel:
    """
    Represents a single Printables model that passed our license filter.

    Attributes:
        model_id:    Unique numeric ID assigned by Printables (as a string).
        name:        Display name of the model.
        url:         Direct URL to the model page on printables.com.
        description: Short summary/description from the model's author.
        license:     License name (e.g. "CC0", "CC BY").
    """

    model_id: str
    name: str
    url: str
    description: str
    license: str


def build_model_url(model_id: str, slug: str) -> str:
    """
    Construct the public URL for a Printables model page.

    Printables URLs follow the pattern:
        https://www.printables.com/model/{id}-{slug}

    The slug is the URL-safe version of the model name (lowercase, hyphens).
    Both the ID and slug are needed — the ID uniquely identifies the model,
    the slug makes the URL human-readable.

    Args:
        model_id: The numeric model ID (e.g. "848945").
        slug:     The URL slug (e.g. "miniature-dragon-statue").

    Returns:
        Full URL string, e.g. "https://www.printables.com/model/848945-miniature-dragon-statue"
    """
    return f"https://www.printables.com/model/{model_id}-{slug}"


def is_commercially_allowed(license_data: dict) -> bool:
    """
    Determine whether a model's license permits commercial use (selling prints).

    We apply TWO checks — both must pass:
      1. The Printables API's own `disallowCommercialUse` flag must be False.
         This is the primary machine-readable signal.
      2. The license name must be in our explicit allowlist.
         This ensures we only include the three license types the user wants,
         and excludes CC BY-SA (which technically allows commercial use but
         has ShareAlike requirements the user opted out of).

    Args:
        license_data: The `license` object from the GraphQL response, e.g.:
                      {"name": "CC BY", "disallowCommercialUse": false}

    Returns:
        True if the model can be sold, False otherwise.
    """
    if license_data is None:
        # Some models may have no license data — treat as not allowed.
        logger.debug("Model has no license data — skipping.")
        return False

    # Primary check: Printables' own commercial use flag.
    if license_data.get("disallowCommercialUse", True):
        return False

    # Secondary check: our explicit license name allowlist.
    license_name = license_data.get("name", "")
    return license_name in ALLOWED_LICENSE_NAMES


@retry(
    # Retry up to 3 times on network errors before giving up.
    stop=stop_after_attempt(3),
    # Wait 2s, then 4s, then 8s between retries (exponential backoff).
    # This avoids hammering the API when it's temporarily unavailable.
    wait=wait_exponential(multiplier=1, min=2, max=10),
    # Only retry on network/HTTP errors, not on programming errors.
    retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
    # Log a message before each retry so we can see it in the logs.
    before_sleep=before_sleep_log(logger, logging.WARNING),
)
def _post_graphql(query: str, variables: dict) -> dict:
    """
    Send a GraphQL POST request to the Printables API and return the JSON response.

    This function is decorated with @retry, which means if it raises an
    httpx.HTTPError or TimeoutException, tenacity will automatically wait
    and try again (up to 3 times total).

    Args:
        query:     The GraphQL query string.
        variables: A dict of variables to inject into the query (e.g. {"limit": 100}).

    Returns:
        The parsed JSON response as a Python dict.

    Raises:
        httpx.HTTPStatusError: If the server returns a 4xx/5xx after all retries.
        httpx.TimeoutException: If the request times out after all retries.
    """
    # A browser-like User-Agent helps avoid getting blocked.
    # Being descriptive in the User-Agent is also good practice so the site
    # owner knows what's hitting their API if they check logs.
    headers = {
        "Content-Type": "application/json",
        "User-Agent": (
            "sellable-scraper/1.0 "
            "(3D printing business tool; github.com/Santa-Claws/sellable-scraper)"
        ),
    }

    # httpx.post with a timeout — never let a slow server hang forever.
    # 30 seconds is generous but not infinite.
    response = httpx.post(
        GRAPHQL_URL,
        json={"query": query, "variables": variables},
        headers=headers,
        timeout=30.0,
    )

    # raise_for_status() converts 4xx/5xx responses into exceptions,
    # which tenacity can then catch and retry.
    response.raise_for_status()

    return response.json()


def fetch_trending_models(limit: int = 100) -> list[PrintablesModel]:
    """
    Fetch trending Printables models from the past 30 days and filter for
    commercially sellable licenses.

    This is the main entry point for the scraper. It:
      1. POSTs the GraphQL query to api.printables.com
      2. Extracts the list of models from the response
      3. Filters out models that don't allow commercial use
      4. Returns a list of PrintablesModel objects ready to write to the Sheet

    Args:
        limit: Maximum number of trending models to request. Printables caps
               this at around 100. More won't hurt — you'll just get ≤100 back.

    Returns:
        List of PrintablesModel objects that passed the license filter.
        May be empty if the API returns no commercially-allowed models.

    Raises:
        Exception: Propagates any exception from _post_graphql after all retries.
    """
    logger.info(f"Fetching top {limit} trending models from Printables...")

    response_data = _post_graphql(TRENDING_QUERY, {"limit": limit})

    # Navigate the GraphQL response structure.
    # The structure mirrors the query: data → prints → items → [list of models]
    try:
        items = response_data["data"]["prints"]["items"]
    except (KeyError, TypeError) as e:
        # If the API response shape changes, this gives us a clear error.
        logger.error(
            f"Unexpected GraphQL response shape. "
            f"The Printables API may have changed. Raw response: {response_data}"
        )
        raise ValueError(f"Unexpected API response structure: {e}") from e

    logger.info(f"Got {len(items)} models from Printables API.")

    # Filter and convert to our dataclass
    allowed: list[PrintablesModel] = []
    for item in items:
        license_data = item.get("license")

        if not is_commercially_allowed(license_data):
            logger.debug(
                f"Skipping '{item.get('name')}' — "
                f"license: {license_data.get('name') if license_data else 'none'}"
            )
            continue

        model = PrintablesModel(
            model_id=str(item["id"]),
            name=item.get("name", "Untitled"),
            url=build_model_url(str(item["id"]), item.get("slug", "")),
            description=item.get("summary") or "",
            license=license_data["name"],
        )
        allowed.append(model)

    logger.info(
        f"{len(allowed)} of {len(items)} models passed the commercial license filter."
    )
    return allowed
