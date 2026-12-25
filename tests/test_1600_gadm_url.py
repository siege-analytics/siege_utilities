"""Regression tests for #1600.

GADMProvider built `gadm{version}_{country}_{level}.json` with version='4.1',
yielding `gadm4.1_DEU_1.json` — but GADM 4.1 publishes `gadm41_DEU_1.json`
(version digits only in the filename, dotted in the directory), and levels >= 1
ship as `.json.zip`. ISO-3 codes were neither upper-cased nor validated, and a
fetch 404 was not wrapped in BoundaryFetchError.
"""

from unittest.mock import MagicMock, patch

import pytest

from siege_utilities.geo.providers.boundary_providers import (
    BoundaryFetchError,
    GADMProvider,
)


class TestGADMUrl:
    def test_admin1_url_uses_version_digits_upper_iso3_and_zip(self):
        url = GADMProvider()._gadm_url("deu", 1)
        # Directory keeps the dotted version; the filename uses digits only.
        assert "/gadm/gadm4.1/json/gadm41_DEU_1.json.zip" in url
        # The bug's string must be gone.
        assert "gadm4.1_DEU" not in url
        assert "gadm4.1_deu" not in url
        # Zipped levels are read through the GDAL zip VFS.
        assert url.startswith("/vsizip/")

    def test_level0_url_is_plain_json_no_zip(self):
        url = GADMProvider()._gadm_url("FRA", 0)
        assert url == (
            "https://geodata.ucdavis.edu/gadm/gadm4.1/json/gadm41_FRA_0.json"
        )

    def test_lowercase_iso3_is_uppercased(self):
        assert "gadm41_DEU_1" in GADMProvider()._gadm_url("deu", 1)


class TestGADMValidationAndErrors:
    def test_invalid_iso3_raises_value_error(self):
        with pytest.raises(ValueError):
            GADMProvider().get_boundary("admin1", country_code="DE")

    @patch("siege_utilities.files.remote.download_file")
    @patch("geopandas.read_file")
    def test_fetch_failure_wrapped_in_boundary_fetch_error(self, mock_read, mock_download):
        # Mock the bounded HTTP download (no live network) so this asserts the
        # 404 -> BoundaryFetchError wrapping deterministically; the error is
        # raised by the local read step.
        mock_read.side_effect = RuntimeError("HTTP 404")
        with pytest.raises(BoundaryFetchError):
            GADMProvider().get_boundary("admin1", country_code="DEU")

    @patch("siege_utilities.files.remote.download_file")
    @patch("geopandas.read_file")
    def test_success_still_returns(self, mock_read, mock_download):
        # Mock BOTH the bounded HTTP download and the local parse so the success
        # path is deterministic and offline (#2542). The pre-fix test patched
        # only geopandas.read_file and left the real download_file to hit the
        # live GADM host (geodata.ucdavis.edu), which flaked CI with a 60s
        # ReadTimeout on the test(3.12) + geo-without-GDAL legs of unrelated PRs.
        mock_read.return_value = MagicMock(name="gdf")
        result = GADMProvider().get_boundary("country", country_code="FRA")
        assert result is not None
        # The level-0 country fetch downloads the plain .json (no zip VFS) over
        # the bounded request before the local read (#1600 URL shape).
        mock_download.assert_called_once()
        assert mock_download.call_args.args[0] == (
            "https://geodata.ucdavis.edu/gadm/gadm4.1/json/gadm41_FRA_0.json"
        )
