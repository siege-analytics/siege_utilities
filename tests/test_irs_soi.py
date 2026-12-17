"""Tests for IRS SOI ZIP-code data helper (#539)."""

import csv
from unittest.mock import patch, MagicMock

import pandas as pd

from siege_utilities.economic.irs.soi import IRSSOIFiles, DEFAULT_CACHE_DIR


class TestIRSSOIFilesURL:
    """url_for builds the real IRS all-states download URL (#1577)."""

    def test_default_url_pattern(self):
        # Real published name: a single all-states file with a TWO-DIGIT
        # year (verified live). The old {year}zpallagi{state}.csv 404s.
        files = IRSSOIFiles.__new__(IRSSOIFiles)
        url = files.url_for(2020)
        assert url == "https://www.irs.gov/pub/irs-soi/20zpallagi.csv"

    def test_two_digit_year_zero_padded(self):
        files = IRSSOIFiles.__new__(IRSSOIFiles)
        assert files.url_for(2005) == "https://www.irs.gov/pub/irs-soi/05zpallagi.csv"

    def test_different_year(self):
        files = IRSSOIFiles.__new__(IRSSOIFiles)
        url = files.url_for(2019)
        assert url == "https://www.irs.gov/pub/irs-soi/19zpallagi.csv"

    def test_url_override_used_verbatim(self):
        files = IRSSOIFiles.__new__(IRSSOIFiles)
        override = "https://www.irs.gov/pub/irs-soi/20zpallagi_v2.csv"
        assert files.url_for(2020, url_override=override) == override


class TestIRSSOIFilesParse:
    """parse normalizes ZIP and FIPS codes."""

    def _write_csv(self, path, rows):
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rows[0].keys())
            w.writeheader()
            w.writerows(rows)

    def test_zero_pads_zipcode(self, tmp_path):
        csv_path = tmp_path / "soi.csv"
        self._write_csv(csv_path, [
            {"ZIPCODE": "1234", "STATEFIPS": "6", "N1": "100"},
        ])
        files = IRSSOIFiles(cache_dir=tmp_path)
        df = files.parse(csv_path)
        assert df["ZIPCODE"].iloc[0] == "01234"
        assert df["STATEFIPS"].iloc[0] == "06"

    def test_preserves_full_zip(self, tmp_path):
        csv_path = tmp_path / "soi.csv"
        self._write_csv(csv_path, [
            {"ZIPCODE": "78701", "STATEFIPS": "48", "N1": "200"},
        ])
        files = IRSSOIFiles(cache_dir=tmp_path)
        df = files.parse(csv_path)
        assert df["ZIPCODE"].iloc[0] == "78701"


class TestIRSSOIFilesDownload:
    """download caches and returns the all-states CSV path (#1577)."""

    def test_returns_cached_path(self, tmp_path):
        cached = tmp_path / "2020_zpallagi.csv"
        cached.write_text("ZIPCODE,N1\n78701,100\n")
        files = IRSSOIFiles(cache_dir=tmp_path)
        result = files.download(2020)
        assert result == cached

    @patch("siege_utilities.economic.irs.soi.requests.get")
    def test_downloads_when_not_cached(self, mock_get, tmp_path):
        mock_resp = MagicMock()
        mock_resp.iter_content.return_value = [b"ZIPCODE,N1\n78701,100\n"]
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_get.return_value = mock_resp
        files = IRSSOIFiles(cache_dir=tmp_path)
        result = files.download(2020)
        assert result.exists()
        assert result.name == "2020_zpallagi.csv"
        # The all-states two-digit-year URL is what gets fetched.
        called_url = mock_get.call_args[0][0]
        assert called_url == "https://www.irs.gov/pub/irs-soi/20zpallagi.csv"
        mock_get.assert_called_once()

    @patch("siege_utilities.economic.irs.soi.requests.get")
    def test_url_override_is_fetched(self, mock_get, tmp_path):
        mock_resp = MagicMock()
        mock_resp.iter_content.return_value = [b"ZIPCODE,N1\n78701,100\n"]
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_get.return_value = mock_resp
        files = IRSSOIFiles(cache_dir=tmp_path)
        override = "https://example.test/custom_zpallagi.csv"
        files.download(2020, url_override=override)
        assert mock_get.call_args[0][0] == override


class TestIRSSOIFilesLoad:
    """load combines download + parse and filters by state in data (#1577)."""

    def test_load_returns_dataframe(self, tmp_path):
        cached = tmp_path / "2020_zpallagi.csv"
        cached.write_text("ZIPCODE,STATE,STATEFIPS,N1\n78701,TX,48,100\n")
        files = IRSSOIFiles(cache_dir=tmp_path)
        df = files.load(2020, "tx")
        assert isinstance(df, pd.DataFrame)
        assert len(df) == 1
        assert df["ZIPCODE"].iloc[0] == "78701"

    def test_state_filter_on_all_states_file(self, tmp_path):
        # The published file is ALL states; load(state) must filter in data.
        cached = tmp_path / "2020_zpallagi.csv"
        cached.write_text(
            "ZIPCODE,STATE,STATEFIPS,N1\n"
            "78701,TX,48,100\n"
            "02134,MA,25,200\n"
            "90001,CA,06,300\n"
        )
        files = IRSSOIFiles(cache_dir=tmp_path)
        df = files.load(2020, "ma")
        assert list(df["STATE"]) == ["MA"]
        assert df["ZIPCODE"].iloc[0] == "02134"

    def test_no_state_returns_all_rows(self, tmp_path):
        cached = tmp_path / "2020_zpallagi.csv"
        cached.write_text(
            "ZIPCODE,STATE,N1\n78701,TX,100\n02134,MA,200\n"
        )
        files = IRSSOIFiles(cache_dir=tmp_path)
        df = files.load(2020)
        assert len(df) == 2


class TestIRSSOIFilesInit:
    """Constructor creates cache directory."""

    def test_default_cache_dir(self):
        assert DEFAULT_CACHE_DIR.name == "irs_soi"

    def test_custom_cache_dir(self, tmp_path):
        custom = tmp_path / "my_cache"
        files = IRSSOIFiles(cache_dir=custom)
        assert files.cache_dir == custom
        assert custom.exists()


class TestLazyImport:
    """IRSSOIFiles is accessible from economic package."""

    def test_import_from_economic(self):
        from siege_utilities.economic import IRSSOIFiles as Cls
        assert Cls is IRSSOIFiles

    def test_import_from_irs(self):
        from siege_utilities.economic.irs import IRSSOIFiles as Cls
        assert Cls is IRSSOIFiles
