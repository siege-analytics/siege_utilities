"""Tests for siege_utilities.education.nces.files (SU#534)."""

from unittest.mock import patch

import pytest

from siege_utilities.education.nces import NCESFiles


class TestParseSchoolYear:

    def test_basic(self):
        assert NCESFiles._parse_school_year("2022-23") == (2022, 2023)

    def test_decade_rollover(self):
        assert NCESFiles._parse_school_year("2009-10") == (2009, 2010)

    def test_century_rollover(self):
        # The fix from socialwarehouse PR #218 — suffix is decorative;
        # end = start + 1 always.
        assert NCESFiles._parse_school_year("2099-00") == (2099, 2100)

    def test_invalid_format_raises(self):
        with pytest.raises(ValueError):
            NCESFiles._parse_school_year("2022")


def test_import_paths():
    """Documented import paths resolve to the same class."""
    from siege_utilities.education.nces import NCESFiles as n1
    from siege_utilities.education.nces.files import NCESFiles as n2

    assert n1 is n2


class TestUrlOverride:
    """Every CCD/EDGE loader accepts a url_override (#1577 item 1).

    The published CCD file names carry an unpredictable release-date suffix,
    so a caller must be able to pass the exact URL. Before the fix no loader
    accepted the kwarg (TypeError).
    """

    @pytest.mark.parametrize(
        "method,arg",
        [
            ("load_ccd_directory", "2022-23"),
            ("load_ccd_nonfiscal", "2022-23"),
            ("load_ccd_finance", "2022-23"),
            ("load_ccd_school_directory", "2022-23"),
            ("load_ccd_school_nonfiscal", "2022-23"),
            ("load_edge_district_demographics", "2018-22"),
        ],
    )
    def test_url_override_is_fetched(self, method, arg, tmp_path):
        files = NCESFiles(cache_dir=tmp_path)
        override = "https://nces.ed.gov/ccd/data/zip/custom_release_083023.zip"

        with patch.object(NCESFiles, "_download_zip") as mock_zip, patch.object(
            NCESFiles, "_stream_download", return_value=b"LEAID\n0100001\n"
        ), patch("siege_utilities.education.nces.files.pd.read_csv") as mock_read:
            # Point the CCD path through a real temp file; EDGE reads directly.
            fixture = tmp_path / "f.csv"
            fixture.write_text("LEAID\n0100001\n")
            mock_zip.return_value = fixture
            mock_read.return_value = "DF"

            getattr(files, method)(arg, url_override=override)

            if method == "load_edge_district_demographics":
                # EDGE downloads the override directly; no zip indirection.
                # read_csv is called on the cached csv path.
                assert mock_read.called
            else:
                assert mock_zip.call_args[0][0] == override


class TestLeadingZeroDtypes:
    """CCD identifier columns with leading zeros stay str (#1577 items 3/4)."""

    def _fixture(self, tmp_path):
        # A CCD directory row for a Massachusetts district: FIPST=25,
        # CONUM=25017, LZIP=02134, ST_LEAID with a leading zero.
        path = tmp_path / "ccd.csv"
        path.write_text(
            "LEAID,FIPST,CONUM,LZIP,MZIP,ST_LEAID\n"
            "0100001,06,06075,02134,02134,00123\n"
        )
        return path

    def test_zip_fips_stay_str(self, tmp_path):
        files = NCESFiles(cache_dir=tmp_path)
        fixture = self._fixture(tmp_path)
        with patch.object(NCESFiles, "_download_zip", return_value=fixture):
            df = files.load_ccd_directory("2022-23")
        # Parsed as int these would be 6, 6075, 2134, 123 — assert they didn't.
        assert df["FIPST"].iloc[0] == "06"
        assert df["CONUM"].iloc[0] == "06075"
        assert df["LZIP"].iloc[0] == "02134"
        assert df["MZIP"].iloc[0] == "02134"
        assert df["ST_LEAID"].iloc[0] == "00123"
