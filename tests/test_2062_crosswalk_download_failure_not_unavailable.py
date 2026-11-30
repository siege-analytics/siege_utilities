"""A download failure on a PUBLISHED step is not an availability signal (#2062, #1408).

Reviewer-authored: this test was written by the independent reviewer of PR
#1775 (#1408) and is adopted unchanged apart from this docstring. Only
CrosswalkUnavailable lets the longitudinal aligner fall back to areal
interpolation, so the crosswalk client must let a connection failure or an
HTTP error status on a published step (2010->2020 tract) reach the caller as
the download error. If the client re-raised it as CrosswalkUnavailable, the
aligner would silently answer a network failure with areal interpolation.
"""
from unittest.mock import patch

import pandas as pd
import pytest
import requests

from siege_utilities.geo.crosswalk import crosswalk_client
from siege_utilities.geo.crosswalk.crosswalk_client import CrosswalkClient, CrosswalkUnavailable
from siege_utilities.geo.timeseries.longitudinal_data import LongitudinalAligner


class _ServiceUnavailable:
    status_code = 503
    text = ""

    def raise_for_status(self):
        raise requests.HTTPError("503 Server Error", response=self)


def _network_down(*args, **kwargs):
    raise requests.ConnectionError("network down")


def _http_503(*args, **kwargs):
    return _ServiceUnavailable()


@pytest.mark.parametrize("fake_get, expected", [
    (_network_down, requests.ConnectionError),
    (_http_503, requests.HTTPError),
])
def test_download_failure_on_a_published_step_is_not_unavailable(
    tmp_path, monkeypatch, fake_get, expected,
):
    # 2010->2020 tract IS published. A failed download must reach the caller as
    # the download error, never as CrosswalkUnavailable, and the aligner must
    # not answer it with areal interpolation.
    monkeypatch.setattr(crosswalk_client.requests, "get", fake_get)
    client = CrosswalkClient(cache_dir=tmp_path)
    monkeypatch.setattr(crosswalk_client, "_default_client", client)

    with pytest.raises(expected) as exc_info:
        client.get_crosswalk(2010, 2020, "tract")
    assert not isinstance(exc_info.value, CrosswalkUnavailable)

    data = pd.DataFrame({"GEOID": ["06001400100"], "pop": [100.0]})
    aligner = LongitudinalAligner(target_vintage=2020, geography="tract")
    with patch.object(aligner, "_apply_areal_interpolation", return_value=data.copy()) as areal:
        with pytest.raises(expected) as exc_info:
            aligner.align(data, 2010, intensive_columns=[])
    assert not isinstance(exc_info.value, CrosswalkUnavailable)
    areal.assert_not_called()
    assert list(tmp_path.iterdir()) == []
