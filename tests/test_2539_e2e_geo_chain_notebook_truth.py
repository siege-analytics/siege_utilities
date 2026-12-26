"""Pin the real assertions in the geo composition-chain E2E notebook (#2539 B1).

This guards against the notebook decaying into a "it ran" smoke test: the
end-to-end journey must keep asserting the composed outcomes at every seam
(geocode GEOIDs, the one-to-one boundary join, conserved areal overlay, the
GeoJSON round-trip) and must keep showcasing the 9.0.0 BREAKING #1944 PL
94-171 geo-header rename (corrected names emitted; deprecated aliases toggled
by the compatibility flag with a #1944 DeprecationWarning).
"""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest


NOTEBOOK = (
    Path(__file__).resolve().parents[1]
    / "notebooks/e2e/01_geo_composition_chain.ipynb"
)


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    if not NOTEBOOK.exists():
        pytest.skip(f"{NOTEBOOK} not present")
    nb = nbformat.read(NOTEBOOK, as_version=4)
    nbformat.validate(nb)
    return {cell.id: cell.source for cell in nb.cells if cell.cell_type == "code"}


def test_geocode_cell_asserts_exact_tract_geoids(code: dict[str, str]) -> None:
    src = code["geocode"]
    # Driven by an in-process BatchGeocoder backend (no network, no patched
    # external geocoder) so it is deterministic and immune to the shared geo-lane
    # offline harness that substitutes census_geocoder._get_geocoder.
    assert "class FixtureBatchGeocoder(BatchGeocoder):" in src
    assert "CompositeBatchGeocoder([FixtureBatchGeocoder()]).geocode(" in src
    assert 'geocoded_frame.input_id.tolist() == ["addr-a", "addr-b"]' in src
    assert 'geocoded_frame.tract_geoid.tolist() == ["06037000100", "06037000200"]' in src


def test_boundary_join_cell_asserts_one_to_one_merge(code: dict[str, str]) -> None:
    src = code["boundary-join"]
    assert 'resolve_boundary_provider("us")' in src
    assert "prepare_geoid_for_join(attributes" in src
    assert 'validate="one_to_one"' in src
    assert 'normalized.GEOID.tolist() == geocoded_frame.tract_geoid.tolist()' in src
    # Must prove the caller frame is not mutated.
    assert '"GEOID" not in attributes.columns' in src


def test_overlay_cell_asserts_population_conserved(code: dict[str, str]) -> None:
    src = code["overlay"]
    assert "interpolate_areal(" in src
    assert "np.testing.assert_allclose(result.data.population, [50, 200, 150]" in src
    assert "math.isclose(result.data.population.sum(), 400.0" in src


def test_choropleth_cell_asserts_geojson_roundtrip(code: dict[str, str]) -> None:
    src = code["choropleth-output"]
    assert "classify_choropleth(result.data" in src
    assert 'convert_spatial_format(result.data, "geojson"' in src
    assert "gpd.read_file(geojson_path)" in src
    assert "np.testing.assert_allclose(loaded.population, [50, 200, 150]" in src


def test_pl1944_cell_asserts_breaking_change(code: dict[str, str]) -> None:
    src = code["pl-1944"]
    # Real public entry point, driven end to end with only acquisition substituted.
    assert "get_pl_data(" in src
    assert 'patch.object(PLFileDownloader, "_archive_once"' in src
    # Corrected #1944 names must be emitted regardless of the compat flag.
    for corrected in ("CHARITER", "AIANHH", "AIHHTLI"):
        assert corrected in src
    # Deprecated aliases toggle on the flag, and the warning must cite #1944.
    assert 'all(name in with_aliases.columns for name in alias_names)' in src
    assert 'not any(name in without_aliases.columns for name in alias_names)' in src
    assert 'any("#1944" in m for m in deprecation_messages)' in src
    assert 'with_aliases["GEOID"].tolist() == ["06037000100", "06037000200"]' in src
