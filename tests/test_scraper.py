"""
test_scraper.py — Tests for scraper.py

We test three things:
  1. License filtering logic (is_commercially_allowed)
  2. URL construction (build_model_url)
  3. The full fetch_trending_models function (with HTTP mocked)

WHY MOCK THE HTTP REQUEST?
    We don't want tests to make real network calls because:
      - Tests would break if Printables is down or changes their API
      - Tests would be slow (network round-trip)
      - We'd be sending unnecessary traffic to their servers

    `pytest-mock` provides a `mocker` fixture that lets us replace any
    function with a fake version for the duration of one test.
    The real httpx.post never runs — our fake returns a pre-built response.
"""

import pytest
import scraper
from scraper import (
    PrintablesModel,
    build_model_url,
    is_commercially_allowed,
    fetch_trending_models,
)


# ── is_commercially_allowed ────────────────────────────────────────────────────


class TestIsCommerciallyAllowed:
    """Tests for the license filter function."""

    def test_cc0_is_allowed(self):
        """CC0 = Public Domain. Always commercially usable."""
        assert is_commercially_allowed({"name": "CC0", "disallowCommercialUse": False})

    def test_cc_by_is_allowed(self):
        """CC BY = Attribution only. Commercially usable."""
        assert is_commercially_allowed({"name": "CC BY", "disallowCommercialUse": False})

    def test_cc_by_nd_is_allowed(self):
        """CC BY-ND = No Derivatives. Can sell prints, just can't remix the STL."""
        assert is_commercially_allowed({"name": "CC BY-ND", "disallowCommercialUse": False})

    def test_cc_by_nc_is_rejected(self):
        """CC BY-NC = NonCommercial. Explicitly not allowed."""
        assert not is_commercially_allowed({"name": "CC BY-NC", "disallowCommercialUse": True})

    def test_cc_by_nc_sa_is_rejected(self):
        """CC BY-NC-SA = NonCommercial + ShareAlike. Not allowed."""
        assert not is_commercially_allowed({"name": "CC BY-NC-SA", "disallowCommercialUse": True})

    def test_cc_by_nc_nd_is_rejected(self):
        """CC BY-NC-ND = NonCommercial + No Derivatives. Not allowed."""
        assert not is_commercially_allowed({"name": "CC BY-NC-ND", "disallowCommercialUse": True})

    def test_cc_by_sa_is_rejected_by_allowlist(self):
        """
        CC BY-SA is technically commercial but excluded by our explicit allowlist.
        The user opted out of ShareAlike requirements.
        Note: disallowCommercialUse=False here — it's our name check that blocks it.
        """
        assert not is_commercially_allowed({"name": "CC BY-SA", "disallowCommercialUse": False})

    def test_none_license_is_rejected(self):
        """Models with no license data should be treated as not allowed."""
        assert not is_commercially_allowed(None)

    def test_disallow_flag_overrides_name(self):
        """
        Even if the name is in our allowlist, if disallowCommercialUse is True
        we should still reject it. This guards against API inconsistencies.
        """
        assert not is_commercially_allowed({"name": "CC BY", "disallowCommercialUse": True})

    def test_unknown_license_name_is_rejected(self):
        """A license name we don't recognize should be rejected conservatively."""
        assert not is_commercially_allowed({"name": "CUSTOM", "disallowCommercialUse": False})


# ── build_model_url ────────────────────────────────────────────────────────────


class TestBuildModelUrl:
    """Tests for URL construction."""

    def test_basic_url(self):
        url = build_model_url("123456", "cool-dragon")
        assert url == "https://www.printables.com/model/123456-cool-dragon"

    def test_url_with_complex_slug(self):
        url = build_model_url("99", "miniature-dnd-terrain-set-v2")
        assert url == "https://www.printables.com/model/99-miniature-dnd-terrain-set-v2"

    def test_url_with_empty_slug(self):
        """Empty slug should still produce a valid (if ugly) URL."""
        url = build_model_url("1", "")
        assert url == "https://www.printables.com/model/1-"

    def test_url_starts_with_https(self):
        url = build_model_url("42", "some-model")
        assert url.startswith("https://www.printables.com/")


# ── fetch_trending_models ──────────────────────────────────────────────────────


# A fake GraphQL response that mimics what Printables actually returns.
# This is what _post_graphql would return if it made a real network call.
FAKE_API_RESPONSE = {
    "data": {
        "prints": {
            "items": [
                {
                    "id": "111",
                    "name": "Dragon Egg",
                    "slug": "dragon-egg",
                    "summary": "Beautiful dragon egg for display.",
                    "license": {"name": "CC0", "disallowCommercialUse": False},
                },
                {
                    "id": "222",
                    "name": "Phone Stand",
                    "slug": "phone-stand",
                    "summary": "Adjustable phone holder.",
                    "license": {"name": "CC BY-NC", "disallowCommercialUse": True},
                },
                {
                    "id": "333",
                    "name": "Miniature Knight",
                    "slug": "miniature-knight",
                    "summary": "Detailed knight for tabletop gaming.",
                    "license": {"name": "CC BY", "disallowCommercialUse": False},
                },
            ]
        }
    }
}


class TestFetchTrendingModels:
    """Tests for the full fetch pipeline with mocked HTTP."""

    def test_returns_only_commercial_models(self, mocker):
        """
        Of the 3 fake models, only 2 have commercial licenses (CC0 and CC BY).
        The CC BY-NC model should be filtered out.
        """
        # Replace _post_graphql with a function that returns our fake data.
        # `mocker.patch` is provided by pytest-mock and undoes the patch
        # automatically after the test completes.
        mocker.patch("scraper._post_graphql", return_value=FAKE_API_RESPONSE)

        result = fetch_trending_models(limit=10)

        assert len(result) == 2
        names = {m.name for m in result}
        assert "Dragon Egg" in names
        assert "Miniature Knight" in names
        assert "Phone Stand" not in names

    def test_returns_printables_model_objects(self, mocker):
        """Results should be PrintablesModel instances with correct fields."""
        mocker.patch("scraper._post_graphql", return_value=FAKE_API_RESPONSE)

        result = fetch_trending_models()

        for model in result:
            assert isinstance(model, PrintablesModel)
            assert model.model_id
            assert model.url.startswith("https://www.printables.com/model/")
            assert model.license in ("CC0", "CC BY", "CC BY-ND")

    def test_url_is_constructed_correctly(self, mocker):
        """Check that model IDs and slugs are combined into valid URLs."""
        mocker.patch("scraper._post_graphql", return_value=FAKE_API_RESPONSE)

        result = fetch_trending_models()
        dragon = next(m for m in result if m.model_id == "111")

        assert dragon.url == "https://www.printables.com/model/111-dragon-egg"

    def test_empty_api_response(self, mocker):
        """If Printables returns no models, we should get an empty list (not crash)."""
        empty_response = {"data": {"prints": {"items": []}}}
        mocker.patch("scraper._post_graphql", return_value=empty_response)

        result = fetch_trending_models()
        assert result == []

    def test_all_models_filtered_out(self, mocker):
        """If every model has a non-commercial license, return empty list."""
        nc_only = {
            "data": {
                "prints": {
                    "items": [
                        {
                            "id": "1",
                            "name": "NC Model",
                            "slug": "nc-model",
                            "summary": "Not for sale.",
                            "license": {"name": "CC BY-NC", "disallowCommercialUse": True},
                        }
                    ]
                }
            }
        }
        mocker.patch("scraper._post_graphql", return_value=nc_only)

        result = fetch_trending_models()
        assert result == []

    def test_malformed_api_response_raises(self, mocker):
        """If the API returns an unexpected structure, raise a clear error."""
        mocker.patch("scraper._post_graphql", return_value={"unexpected": "data"})

        with pytest.raises(ValueError, match="Unexpected API response structure"):
            fetch_trending_models()

    def test_model_with_none_summary(self, mocker):
        """Models with a null summary should get an empty string description."""
        response = {
            "data": {
                "prints": {
                    "items": [
                        {
                            "id": "555",
                            "name": "No Description Model",
                            "slug": "no-desc",
                            "summary": None,
                            "license": {"name": "CC0", "disallowCommercialUse": False},
                        }
                    ]
                }
            }
        }
        mocker.patch("scraper._post_graphql", return_value=response)

        result = fetch_trending_models()
        assert len(result) == 1
        assert result[0].description == ""
