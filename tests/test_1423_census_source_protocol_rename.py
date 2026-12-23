"""#1423 item 2: the dual-source Census Protocol is renamed to disambiguate it
from the unrelated TIGER boundary downloader.

Two unrelated classes used to share the name ``CensusDataSource``:

* ``siege_utilities.geo.spatial_data.CensusDataSource`` — the TIGER boundary
  downloader (a concrete ``SpatialDataSource`` subclass), exported from
  ``siege_utilities.geo`` and depended on downstream.
* ``siege_utilities.geo.census._dual_source_types.CensusDataSource`` — the
  dual-source ``Protocol``.

The Protocol is renamed to ``CensusSourceProtocol``; ``CensusDataSource``
remains as a deprecation alias for one minor release.
"""

from __future__ import annotations

from siege_utilities.geo.census import dual_source
from siege_utilities.geo.census._dual_source_types import (
    CensusDataSource as LeafAlias,
)
from siege_utilities.geo.census._dual_source_types import CensusSourceProtocol


def test_protocol_has_new_name():
    assert CensusSourceProtocol.__name__ == "CensusSourceProtocol"


def test_deprecated_alias_is_the_same_object():
    # The alias must resolve to the renamed Protocol (not a copy), from both
    # the leaf module and the dual_source re-export.
    assert LeafAlias is CensusSourceProtocol
    assert dual_source.CensusDataSource is CensusSourceProtocol
    assert dual_source.CensusSourceProtocol is CensusSourceProtocol


def test_both_names_are_exported():
    for name in ("CensusSourceProtocol", "CensusDataSource"):
        assert name in dual_source.__all__
        assert name in _dual_source_types_all()


def _dual_source_types_all():
    from siege_utilities.geo.census import _dual_source_types
    return _dual_source_types.__all__


def test_downloader_is_a_distinct_class_not_the_protocol():
    # The TIGER downloader keeps its name and must NOT be the dual-source
    # Protocol — proving the collision is resolved.
    from siege_utilities.geo.spatial_data import CensusDataSource as Downloader

    assert Downloader is not CensusSourceProtocol
    assert Downloader.__module__.endswith("geo.spatial_data")
    assert CensusSourceProtocol.__module__.endswith("geo.census._dual_source_types")
