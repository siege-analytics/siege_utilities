"""The forward fallback driven through the REAL crosswalk client, not a stand-in (#1494, #1408).

Only the areal step is stubbed (it needs boundary downloads), and the network
is blocked. Every documented unpublished case, including a geography listed
with False, must reach the aligner as CrosswalkUnavailable before any cache
read or download, and only that error falls back to areal interpolation.
"""
import logging
from unittest.mock import patch

import pandas as pd
import pytest

from siege_utilities.geo.crosswalk import crosswalk_client
from siege_utilities.geo.timeseries.longitudinal_data import LongitudinalAligner


def _trip_on_cache_access(monkeypatch):
    """Make any cache-validity check or cache read fail loudly (#2080).

    An unpublished crosswalk must raise ``CrosswalkUnavailable`` from the
    availability guard *before* the client ever consults the cache. The empty
    ``tmp_path`` / no-download assertions do not catch a cache lookup moved
    ahead of that guard: a read of an empty cache writes no file and downloads
    nothing, so the test would still pass while ``get_crosswalk`` happily
    returned cached data for an "unpublished" key. These tripwires turn that
    reorder red instead. Patched on the class so every client instance trips,
    including the aligner's default client.
    """

    def _no_cache_check(self, *args, **kwargs):
        raise AssertionError(
            "cache validity was checked before the availability guard (#2080)"
        )

    def _no_cache_read(self, *args, **kwargs):
        raise AssertionError(
            "cache was read before the availability guard (#2080)"
        )

    monkeypatch.setattr(
        crosswalk_client.CrosswalkClient, "_is_cache_valid", _no_cache_check
    )
    monkeypatch.setattr(
        crosswalk_client.CrosswalkClient, "_load_from_cache", _no_cache_read
    )


@pytest.mark.parametrize("source, target, geography, areal_steps", [
    (2000, 2010, "tract", [(2000, 2010)]),
    (2010, 2020, "block", [(2010, 2020)]),
    (2010, 2020, "place", [(2010, 2020)]),
])
def test_forward_unpublished_step_reaches_areal_through_the_real_client(
    tmp_path, monkeypatch, caplog, source, target, geography, areal_steps,
):
    downloads = []

    def no_download(*args, **kwargs):
        downloads.append(args)
        raise AssertionError("an unpublished step must not download")

    monkeypatch.setattr(crosswalk_client.requests, "get", no_download)
    monkeypatch.setattr(
        crosswalk_client, "_default_client", crosswalk_client.CrosswalkClient(cache_dir=tmp_path),
    )
    _trip_on_cache_access(monkeypatch)
    data = pd.DataFrame({
        "GEOID": ["06001000100", "06001000201", "06001000202", "06001000300"],
        "pop": [100.0, 120.0, 80.0, 700.0],
    })
    areal_result = data.assign(pop=[150.0, 150.0, 350.0, 350.0])
    aligner = LongitudinalAligner(target_vintage=target, geography=geography)
    with patch.object(
        aligner, "_apply_areal_interpolation", return_value=areal_result,
    ) as areal, caplog.at_level(logging.WARNING, logger="siege_utilities.geo.timeseries.longitudinal_data"):
        result = aligner.align(data, source, intensive_columns=[])

    assert downloads == []
    assert list(tmp_path.iterdir()) == []
    assert [c.args[1:3] for c in areal.call_args_list] == areal_steps
    assert result.method == "areal"
    assert result.data["pop"].tolist() == [150.0, 150.0, 350.0, 350.0]
    src, tgt = areal_steps[0]
    assert result.warnings == [f"Used areal interpolation for {src}→{tgt} (crosswalk unavailable)"]
    messages = [
        r.getMessage() for r in caplog.records
        if r.levelname == "WARNING" and f"Crosswalk {src}→{tgt} unavailable" in r.getMessage()
    ]
    assert len(messages) == 1 and "not supported" in messages[0], messages


def _blocked_client(tmp_path, monkeypatch):
    downloads = []

    def no_download(*args, **kwargs):
        downloads.append(args)
        raise AssertionError("an unpublished step must not download")

    monkeypatch.setattr(crosswalk_client.requests, "get", no_download)
    client = crosswalk_client.CrosswalkClient(cache_dir=tmp_path)
    monkeypatch.setattr(crosswalk_client, "_default_client", client)
    _trip_on_cache_access(monkeypatch)
    return client, downloads


@pytest.mark.parametrize("source, target, geography", [
    (2000, 2010, "tract"),
    (2000, 2010, "block_group"),
    (2000, 2010, "county"),
    (2010, 2020, "block"),
    (2010, 2020, "place"),
])
def test_every_documented_unpublished_case_raises_crosswalk_unavailable(
    tmp_path, monkeypatch, source, target, geography,
):
    # docs/CENSUS_DATA_GUIDE.md: 2000->2010, and block and place geographies,
    # have no published crosswalk. The real client must say so with
    # CrosswalkUnavailable, before any cache read or download.
    client, downloads = _blocked_client(tmp_path, monkeypatch)
    with pytest.raises(crosswalk_client.CrosswalkUnavailable, match="not supported"):
        client.get_crosswalk(source, target, geography)
    assert downloads == []
    assert list(tmp_path.iterdir()) == []


def test_geography_listed_as_unavailable_raises_crosswalk_unavailable(tmp_path, monkeypatch):
    # A geography may be present in SUPPORTED_CROSSWALK_YEARS with False. The
    # client must treat that as unavailable, not only an absent key.
    monkeypatch.setitem(crosswalk_client.SUPPORTED_CROSSWALK_YEARS[(2010, 2020)], "county", False)
    client, downloads = _blocked_client(tmp_path, monkeypatch)
    with pytest.raises(crosswalk_client.CrosswalkUnavailable, match="not supported"):
        client.get_crosswalk(2010, 2020, "county")
    assert downloads == []
    assert list(tmp_path.iterdir()) == []


def test_geography_listed_as_unavailable_reaches_areal_through_the_aligner(tmp_path, monkeypatch):
    monkeypatch.setitem(crosswalk_client.SUPPORTED_CROSSWALK_YEARS[(2010, 2020)], "county", False)
    _, downloads = _blocked_client(tmp_path, monkeypatch)
    data = pd.DataFrame({"GEOID": ["06001", "06003"], "pop": [100.0, 200.0]})
    areal_result = data.assign(pop=[110.0, 190.0])
    aligner = LongitudinalAligner(target_vintage=2020, geography="county")
    with patch.object(aligner, "_apply_areal_interpolation", return_value=areal_result) as areal:
        result = aligner.align(data, 2010, intensive_columns=[])
    assert downloads == []
    assert [c.args[1:3] for c in areal.call_args_list] == [(2010, 2020)]
    assert result.method == "areal"
    assert result.warnings == ["Used areal interpolation for 2010→2020 (crosswalk unavailable)"]
