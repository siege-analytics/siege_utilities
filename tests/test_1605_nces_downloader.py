"""Regression tests for NCESDownloader defects (#1605).

1. `_find_csv` may return an .xlsx; callers then `pd.read_csv` it and crash.
2. A missing locale code became the integer 0 (phantom locale) instead of <NA>.
(Item 3, partial-extraction cache, is already fixed on develop via the
staging-dir + os.replace publish in `_download_and_extract`.)
"""

from unittest.mock import patch

import pandas as pd
import pytest

from siege_utilities.geo.providers.nces_download import (
    NCESDownloader,
    NCESDownloadError,
)


class TestReadTable:
    """_read_table reads CSV or XLSX as strings and wraps parse errors (#1605-1)."""

    def test_reads_xlsx_as_strings(self, tmp_path):
        xlsx = tmp_path / "data.xlsx"
        pd.DataFrame({"LEAID": ["0100001"], "LOCALE": ["11"]}).to_excel(xlsx, index=False)
        dl = NCESDownloader(cache_dir=str(tmp_path))
        df = dl._read_table(xlsx)
        # Pre-fix: pd.read_csv on an xlsx raised UnicodeDecodeError/ParserError.
        assert list(df.columns) == ["LEAID", "LOCALE"]
        # Read as strings so leading zeros survive (not coerced to 100001).
        assert df["LEAID"].iloc[0] == "0100001"
        assert isinstance(df["LEAID"].iloc[0], str)

    def test_reads_csv_as_strings(self, tmp_path):
        csv = tmp_path / "data.csv"
        csv.write_text("LEAID,LOCALE\n0100001,11\n")
        dl = NCESDownloader(cache_dir=str(tmp_path))
        df = dl._read_table(csv)
        assert df["LEAID"].iloc[0] == "0100001"

    def test_parse_error_wrapped(self, tmp_path):
        # A non-xlsx body with an .xlsx suffix makes read_excel fail; the error
        # must surface as NCESDownloadError, not a raw openpyxl/zip error.
        bad = tmp_path / "broken.xlsx"
        bad.write_text("not,an,excel,file\n")
        dl = NCESDownloader(cache_dir=str(tmp_path))
        with pytest.raises(NCESDownloadError):
            dl._read_table(bad)


class TestDistrictDataXlsx:
    """An archive shipping only XLSX loads successfully (#1605-1)."""

    def test_xlsx_only_extract_loads(self, tmp_path):
        extract = tmp_path / "district_boundaries_2023"
        extract.mkdir()
        pd.DataFrame({
            "LEAID": ["0100001", "0200002"],
            "LEA_NAME": ["District A", "District B"],
            "ST": ["AL", "AK"],
            "LOCALE": ["11", "42"],
        }).to_excel(extract / "districts.xlsx", index=False)

        dl = NCESDownloader(cache_dir=str(tmp_path))
        with patch.object(NCESDownloader, "_download_and_extract", return_value=extract):
            df = dl.download_district_data(2023)
        assert len(df) == 2
        assert df["lea_id"].tolist() == ["0100001", "0200002"]
        assert df["locale_code"].tolist() == [11, 42]


class TestBlankLocaleIsNA:
    """A blank/invalid locale is kept as <NA>, never 0 (#1605-2)."""

    def test_blank_locale_is_na_not_zero(self, tmp_path):
        extract = tmp_path / "district_boundaries_2023"
        extract.mkdir()
        (extract / "districts.csv").write_text(
            "LEAID,LEA_NAME,ST,LOCALE\n"
            "0100001,Has Locale,AL,11\n"
            "0200002,Blank Locale,AK,\n"
        )
        dl = NCESDownloader(cache_dir=str(tmp_path))
        with patch.object(NCESDownloader, "_download_and_extract", return_value=extract):
            df = dl.download_district_data(2023)

        assert str(df["locale_code"].dtype) == "Int64"
        assert df["locale_code"].iloc[0] == 11
        # Pre-fix this was the integer 0 (a phantom locale); must be <NA>.
        assert pd.isna(df["locale_code"].iloc[1])
        assert 0 not in df["locale_code"].dropna().tolist()
