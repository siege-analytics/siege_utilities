"""#2596 — coordinate columns are canonical lat/lon library-wide + drift-guard.

Covers the emitter fixes (the three serializers now emit lat/lon, not
latitude/longitude) and the durable drift-guard scripts/check_coordinate_vocab.py
that keeps it that way (tamper both directions: a divergent emitter → RED,
canonical → GREEN).
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_GUARD = _REPO / "scripts" / "check_coordinate_vocab.py"


def _load_guard():
    spec = importlib.util.spec_from_file_location("check_coordinate_vocab", _GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_guard = _load_guard()


def _flags(src: str):
    v = _guard._Visitor("probe.py")
    v.visit(ast.parse(src))
    return [(f.name, f.qualname) for f in v.findings]


# --- emitter fixes: the three serializers now emit canonical lat/lon ---

class TestEmittersAreCanonical:
    def test_census_serializer_emits_lat_lon(self):
        from siege_utilities.geo.providers.census_geocoder import (
            CensusGeocodeResult, geocode_results_to_dataframe,
        )
        df = geocode_results_to_dataframe([CensusGeocodeResult(matched=True, lat=40.0, lon=-74.0)])
        assert "lat" in df.columns and "lon" in df.columns
        assert "latitude" not in df.columns and "longitude" not in df.columns

    def test_nces_school_location_columns_are_lat_lon(self):
        from siege_utilities.geo.providers.nces_download import SCHOOL_LOCATION_COLUMNS
        assert SCHOOL_LOCATION_COLUMNS["LAT"] == "lat"
        assert SCHOOL_LOCATION_COLUMNS["LON"] == "lon"
        assert "latitude" not in SCHOOL_LOCATION_COLUMNS.values()
        assert "longitude" not in SCHOOL_LOCATION_COLUMNS.values()


# --- drift-guard: tamper both ways ---

class TestCoordinateVocabGuard:
    def test_repo_is_clean(self):
        assert _guard.main([str(_REPO / "siege_utilities")]) == 0

    def test_flags_dict_key_emitter(self):
        assert ("latitude", "f") in _flags('def f():\n    return {"latitude": x, "lon": y}\n')

    def test_flags_subscript_assign_emitter(self):
        assert ("longitude", "f") in _flags('def f():\n    df["longitude"] = v\n')

    def test_flags_rename_map_value(self):
        assert ("latitude", "<module>") in _flags('M = {"LAT": "latitude"}\n')

    def test_flags_columns_list_name(self):
        assert ("latitude", "<module>") in _flags('_COLUMNS = ["id", "latitude", "lon"]\n')

    def test_flags_columns_kwarg(self):
        assert ("longitude", "f") in _flags('def f():\n    return pd.DataFrame(d, columns=["longitude"])\n')

    def test_canonical_lat_lon_is_clean(self):
        assert _flags('def f():\n    df["lat"] = a\n    return {"lon": b}\n') == []

    def test_non_column_keyword_list_not_flagged(self):
        # The generate_docstrings-style keyword list must NOT be flagged
        # (it is not a *COLUMNS list nor a columns= arg).
        assert _flags('kw = ["geo", "coord", "latitude", "longitude", "spatial"]\n') == []

    def test_role_label_string_not_flagged(self):
        # A coordinate role-label passed positionally is not an emitter.
        assert _flags('def f():\n    _check(x, 90, "latitude")\n') == []

    def test_gate_main_fails_on_divergent_emitter(self, tmp_path):
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "m.py").write_text('def f(df):\n    df["latitude"] = 1\n    return df\n')
        assert _guard.main([str(pkg)]) == 1

    def test_gate_main_passes_on_canonical(self, tmp_path):
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "m.py").write_text('def f(df):\n    df["lat"] = 1\n    return df\n')
        assert _guard.main([str(pkg)]) == 0
