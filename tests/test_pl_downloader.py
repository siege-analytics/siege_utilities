"""
Tests for the PL 94-171 redistricting data downloader.

Tests parsing, GEOID construction, caching, and data structure without
making network calls (all downloads are mocked).
"""




class TestPLFileDownloaderImport:
    """Basic import and instantiation tests."""

    def test_import_module(self):
        from siege_utilities.geo.census_files.pl_downloader import PLFileDownloader

        assert PLFileDownloader is not None

    def test_instantiation_creates_cache_dir(self, tmp_path):
        from siege_utilities.geo.census_files.pl_downloader import PLFileDownloader

        cache_dir = tmp_path / "pl_cache"
        dl = PLFileDownloader(cache_dir=cache_dir)
        assert dl.cache_dir == cache_dir
        assert cache_dir.exists()

    def test_default_timeout(self, tmp_path):
        from siege_utilities.geo.census_files.pl_downloader import PLFileDownloader

        dl = PLFileDownloader(cache_dir=tmp_path)
        assert dl.timeout == 300


class TestPLConstants:
    """Tests for PL 94-171 constant definitions."""

    def test_summary_levels_defined(self):
        from siege_utilities.geo.census_files.pl_downloader import SUMMARY_LEVELS

        assert "state" in SUMMARY_LEVELS
        assert "county" in SUMMARY_LEVELS
        assert "tract" in SUMMARY_LEVELS
        assert "block_group" in SUMMARY_LEVELS
        assert "block" in SUMMARY_LEVELS

    def test_summary_level_codes(self):
        from siege_utilities.geo.census_files.pl_downloader import SUMMARY_LEVELS

        assert SUMMARY_LEVELS["state"] == "040"
        assert SUMMARY_LEVELS["county"] == "050"
        assert SUMMARY_LEVELS["tract"] == "140"
        assert SUMMARY_LEVELS["block"] == "750"

    def test_pl_file_types(self):
        from siege_utilities.geo.census_files.pl_downloader import PL_FILE_TYPES

        assert "geo" in PL_FILE_TYPES
        assert "pl1" in PL_FILE_TYPES

    def test_base_urls_defined(self):
        from siege_utilities.geo.census_files.pl_downloader import (
            PL_2020_BASE_URL,
            PL_2010_BASE_URL,
        )

        assert "2020" in PL_2020_BASE_URL
        assert "2010" in PL_2010_BASE_URL

    def test_pl_variable_groups_in_registry(self):
        """Verify PL variable groups are registered in the census registry."""
        from siege_utilities.config.census_registry import VARIABLE_GROUPS

        assert "pl_p1_race" in VARIABLE_GROUPS
        assert "pl_p2_hispanic" in VARIABLE_GROUPS
        assert "pl_p3_race_18plus" in VARIABLE_GROUPS
        assert "pl_p4_hispanic_18plus" in VARIABLE_GROUPS
        assert "pl_p5_group_quarters" in VARIABLE_GROUPS
        assert "pl_h1_housing" in VARIABLE_GROUPS
        assert "pl_redistricting_core" in VARIABLE_GROUPS
        assert "pl_voting_age" in VARIABLE_GROUPS


class TestPLConvenienceFunctions:
    """Tests for module-level convenience functions."""

    def test_get_pl_data_exists(self):
        from siege_utilities.geo.census_files.pl_downloader import get_pl_data

        assert callable(get_pl_data)

    def test_get_pl_blocks_exists(self):
        from siege_utilities.geo.census_files.pl_downloader import get_pl_blocks

        assert callable(get_pl_blocks)

    def test_get_pl_tracts_exists(self):
        from siege_utilities.geo.census_files.pl_downloader import get_pl_tracts

        assert callable(get_pl_tracts)


class TestPLDownloaderMethods:
    """Tests for PLFileDownloader methods (mocked network)."""

    def test_get_data_merges_geo_and_data_and_builds_geoid(self, tmp_path, monkeypatch):
        """get_data must merge the geo header with the data segment on LOGRECNO,
        filter to the requested summary level, and construct the GEOID — not
        merely exist. Seeds the parquet cache so no network is touched (any
        download attempt is a bug), exercising the real post-parse path (#2538).
        """
        import pandas as pd
        from siege_utilities.geo.census_files.pl_downloader import (
            PLFileDownloader,
            _PL_CACHE_SCHEMA_VERSION as V,
        )

        dl = PLFileDownloader(cache_dir=tmp_path)
        # One tract row (SUMLEV 140) that must survive the filter, plus a state
        # row (SUMLEV 040) that must be dropped for a tract request.
        geo = pd.DataFrame(
            {
                "LOGRECNO": ["1", "2"],
                "SUMLEV": ["140", "040"],
                "STATE": ["44", "44"],
                "COUNTY": ["001", "001"],
                "TRACT": ["000100", "000000"],
            }
        )
        geo.to_parquet(tmp_path / f"geo_v{V}_RI_2020.parquet", index=False)
        pd.DataFrame({"LOGRECNO": ["1", "2"], "P1_001N": [1234, 9999]}).to_parquet(
            tmp_path / f"data_v{V}_pl1_RI_2020.parquet", index=False
        )

        def no_network(*_a, **_k):
            raise AssertionError("network must not be hit when the cache is valid")

        monkeypatch.setattr(dl, "_download_archive", no_network)

        out = dl.get_data(
            "RI", 2020, "tract", tables=["P1"], include_deprecated_aliases=False
        )

        # Only the SUMLEV-140 row survives; GEOID = STATE+COUNTY+TRACT; P1 merged.
        assert list(out["GEOID"]) == ["44001000100"]
        assert out["P1_001N"].tolist() == [1234]

    def test_get_data_accepts_state_abbreviation(self, tmp_path):
        """Verify get_data signature accepts standard params."""
        import inspect
        from siege_utilities.geo.census_files.pl_downloader import PLFileDownloader

        sig = inspect.signature(PLFileDownloader.get_data)
        params = list(sig.parameters.keys())
        assert "state" in params
        assert "year" in params
        assert "geography" in params

    def test_cache_key_is_deterministic_across_equivalent_state_spellings(
        self, tmp_path, monkeypatch
    ):
        """The cache filename is keyed on the NORMALIZED state (+year+schema
        version), not the raw input string: 'RI', its FIPS '44', and the full
        name all resolve to the single seeded RI/2020 cache file with no
        download. The old test asserted only hasattr(dl, 'cache_dir') (#2538).
        """
        import pandas as pd
        from siege_utilities.geo.census_files.pl_downloader import (
            PLFileDownloader,
            _PL_CACHE_SCHEMA_VERSION as V,
        )

        dl = PLFileDownloader(cache_dir=tmp_path)
        pd.DataFrame(
            {
                "LOGRECNO": ["1"],
                "SUMLEV": ["140"],
                "STATE": ["44"],
                "COUNTY": ["001"],
                "TRACT": ["000100"],
            }
        ).to_parquet(tmp_path / f"geo_v{V}_RI_2020.parquet", index=False)
        pd.DataFrame({"LOGRECNO": ["1"], "P1_001N": [1234]}).to_parquet(
            tmp_path / f"data_v{V}_pl1_RI_2020.parquet", index=False
        )

        def no_network(*_a, **_k):
            raise AssertionError("network must not be hit; cache key must resolve")

        monkeypatch.setattr(dl, "_download_archive", no_network)

        for spelling in ("RI", "44", "Rhode Island"):
            out = dl.get_data(
                spelling, 2020, "tract", tables=["P1"],
                include_deprecated_aliases=False,
            )
            assert list(out["GEOID"]) == ["44001000100"], spelling


class TestPLTableDefinitions:
    """Tests for PL table column definitions."""

    def test_table_definitions_cover_p1_p5_and_h1_with_labelled_cells(self):
        """PL_TABLES must actually define P1-P5 + H1, each mapping to a real PL
        file segment and carrying labelled cell codes — not merely that the
        attribute exists (#2538)."""
        from siege_utilities.geo.census_files.pl_downloader import PL_TABLES

        for table in ("P1", "P2", "P3", "P4", "P5", "H1"):
            assert table in PL_TABLES, f"missing table definition: {table}"
            entry = PL_TABLES[table]
            assert entry["file"] in {"pl1", "pl2", "pl3", "pl4"}
            columns = entry["columns"]
            assert isinstance(columns, dict) and columns, f"{table} has no columns"
            # Every cell code is prefixed with its table name and carries a label.
            assert all(code.startswith(f"{table}_") for code in columns)
            assert all(isinstance(label, str) and label for label in columns.values())

        # Spot-check a known total cell so a relabelling regression is caught.
        assert PL_TABLES["P1"]["columns"]["P1_001N"] == "Total"
