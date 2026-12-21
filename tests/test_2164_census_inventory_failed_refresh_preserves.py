"""A failed Census inventory refresh must not destroy the last usable list (#2164).

``update_census_inventory`` used to always write the freshly-built inventory to
``save_path``. When every HTTP listing failed it wrote ``{"tiger": {}}`` with a
new ``updated_at`` over a usable snapshot, defeating the disk-backed fallback
from #423 and presenting an empty result as newly fetched.

These are offline regressions: the network boundary (``requests.get``) is
mocked to fail or to return a crafted directory listing; no live Census server
is used.
"""
import json

import pytest
import requests

from siege_utilities.geo import spatial_data


SEEDED = {
    "updated_at": "2020-01-01T00:00:00Z",
    "tiger": {"2020": ["COUNTY", "TRACT"]},
}


def _seed(path):
    path.write_text(json.dumps(SEEDED), encoding="utf-8")


class _Resp:
    """Minimal stand-in for the subset of requests.Response ``_get`` reads."""

    def __init__(self, content: bytes, status_code: int = 200):
        self.content = content
        self.status_code = status_code


def _listing(*dirs: str) -> bytes:
    anchors = "".join(f'<a href="{d}/">{d}</a>' for d in dirs)
    return anchors.encode("utf-8")


@pytest.mark.parametrize(
    "boom",
    [
        requests.exceptions.RequestException("blocked"),
        OSError("socket died"),
    ],
    ids=["request-exception", "os-error"],
)
def test_all_failed_refresh_keeps_usable_inventory(tmp_path, monkeypatch, boom):
    save_path = tmp_path / "census_inventory.json"
    _seed(save_path)

    def always_fail(url, **kwargs):
        raise boom

    monkeypatch.setattr(spatial_data.requests, "get", always_fail)

    result = spatial_data.update_census_inventory(
        years=[2020], include_genz=False, save_path=save_path, request_delay=0
    )

    # Durable contents: the on-disk file is untouched — same tiger entries and
    # the ORIGINAL updated_at, not a fresh empty snapshot.
    on_disk = json.loads(save_path.read_text(encoding="utf-8"))
    assert on_disk == SEEDED

    # Caller-visible failure signal, with the preserved listing returned.
    assert result["failed"] is True
    assert result["complete"] is False
    assert result["tiger"]["2020"] == ["COUNTY", "TRACT"]


def test_mixed_refresh_preserves_failed_year_with_stale_provenance(tmp_path, monkeypatch):
    save_path = tmp_path / "census_inventory.json"
    save_path.write_text(
        json.dumps({
            "updated_at": "2020-01-01T00:00:00Z",
            "tiger": {"2019": ["OLD2019"], "2020": ["COUNTY", "TRACT"]},
        }),
        encoding="utf-8",
    )

    def per_year(url, **kwargs):
        if "TIGER2019/" in url:
            return _Resp(_listing("COUNTY", "PLACE"))  # a fresh 2019 listing
        raise requests.exceptions.RequestException("2020 blocked")

    monkeypatch.setattr(spatial_data.requests, "get", per_year)

    result = spatial_data.update_census_inventory(
        years=[2019, 2020], include_genz=False, save_path=save_path, request_delay=0
    )
    on_disk = json.loads(save_path.read_text(encoding="utf-8"))

    # 2019 is freshly fetched; 2020 is carried forward from the previous snapshot.
    assert on_disk["tiger"]["2019"] == ["COUNTY", "PLACE"]
    assert on_disk["tiger"]["2020"] == ["COUNTY", "TRACT"]
    # The carried year is flagged stale — not presented as newly fetched.
    assert on_disk["stale"]["tiger"] == ["2020"]
    assert on_disk["complete"] is False
    assert result == on_disk


def test_complete_success_writes_valid_json_without_stale(tmp_path, monkeypatch):
    save_path = tmp_path / "census_inventory.json"
    _seed(save_path)

    def ok(url, **kwargs):
        return _Resp(_listing("COUNTY", "TRACT", "BG"))

    monkeypatch.setattr(spatial_data.requests, "get", ok)

    result = spatial_data.update_census_inventory(
        years=[2020], include_genz=False, save_path=save_path, request_delay=0
    )
    on_disk = json.loads(save_path.read_text(encoding="utf-8"))

    assert on_disk["tiger"]["2020"] == ["BG", "COUNTY", "TRACT"]
    assert on_disk["complete"] is True
    assert "stale" not in on_disk
    # updated_at is refreshed (not the seeded one) on a real fetch.
    assert on_disk["updated_at"] != SEEDED["updated_at"]
    assert result == on_disk


def test_all_failed_with_no_previous_writes_empty_but_flagged(tmp_path, monkeypatch):
    # With nothing usable to protect, an all-failed refresh may still write, but
    # it must be honestly flagged incomplete rather than looking like success.
    save_path = tmp_path / "census_inventory.json"

    def always_fail(url, **kwargs):
        raise requests.exceptions.RequestException("blocked")

    monkeypatch.setattr(spatial_data.requests, "get", always_fail)

    spatial_data.update_census_inventory(
        years=[2020], include_genz=False, save_path=save_path, request_delay=0
    )
    on_disk = json.loads(save_path.read_text(encoding="utf-8"))
    assert on_disk["tiger"] == {}
    assert on_disk["complete"] is False
