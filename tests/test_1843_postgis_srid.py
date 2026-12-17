"""#1843: the PostGIS read path never labels unknown or mixed SRIDs as one CRS.

Uses a mocked psycopg2 connection (the pattern of test_1414), so no database
is needed. Geometries are EWKB carrying their SRID, as PostGIS returns them.
"""

import logging
from unittest.mock import MagicMock

import pytest
from shapely import set_srid, to_wkb
from shapely.geometry import Point

from siege_utilities.geo.spatial_transformations import PostGISConnector, SpatialQueryError

LOGGER = "siege_utilities.geo.spatial_transformations"


def _ewkb(point, srid):
    return to_wkb(set_srid(point, srid), include_srid=True)


def _connector(rows, authority=("EPSG", 3857)):
    connector = PostGISConnector.__new__(PostGISConnector)
    connector.connection = MagicMock()
    connector.connection.autocommit = False
    connector.connection.get_transaction_status.return_value = 0  # IDLE
    cursor = connector.connection.cursor.return_value
    cursor.description = [("id",), ("geometry",)]
    cursor.statusmessage = "SELECT 2"
    cursor.__enter__.return_value.fetchone.return_value = authority
    cursor.fetchall.return_value = rows
    return connector, cursor


def test_srid_zero_is_returned_without_a_crs(caplog):
    point = Point(1000000, 2000000)
    connector, cursor = _connector([(1, _ewkb(point, 0)), (2, None)])

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = connector.execute_spatial_query("SELECT id, geometry FROM places")

    assert result.crs is None
    assert result.geometry.iloc[0].equals_exact(point, 0)
    assert any("unknown" in r.getMessage().lower() for r in caplog.records)
    cursor.__enter__.return_value.execute.assert_not_called()  # no spatial_ref_sys lookup


def test_srid_zero_with_an_explicit_crs_uses_the_callers_crs(caplog):
    connector, _ = _connector([(1, _ewkb(Point(1000000, 2000000), 0))])

    with caplog.at_level(logging.WARNING):
        result = connector.execute_spatial_query("SELECT id, geometry FROM places", crs="EPSG:3857")

    assert result.crs.to_epsg() == 3857
    # Labelling unknown coordinates with the caller's CRS is never silent.
    assert any(r.levelno >= logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("srids", [(4326, 3857), (0, 4326), (3857, 0)], ids=["4326+3857", "0+4326", "3857+0"])
def test_mixed_srids_are_rejected(srids):
    rows = [(1, _ewkb(Point(1, 2), srids[0])), (2, None), (3, _ewkb(Point(1000000, 2000000), srids[1]))]
    connector, cursor = _connector(rows)

    with pytest.raises(SpatialQueryError, match="SRID") as raised:
        connector.execute_spatial_query("SELECT id, geometry FROM places")

    for srid in srids:
        assert str(srid) in str(raised.value)
    connector.connection.rollback.assert_called_once()
    connector.connection.commit.assert_not_called()
    cursor.close.assert_called_once()


def test_uniform_srid_on_every_row_keeps_its_crs():
    rows = [(1, None), (2, _ewkb(Point(1000000, 2000000), 3857)), (3, _ewkb(Point(3, 4), 3857))]
    connector, cursor = _connector(rows, authority=("EPSG", 3857))

    result = connector.execute_spatial_query("SELECT id, geometry FROM places")

    assert result.crs.to_epsg() == 3857
    assert result["id"].tolist() == [1, 2, 3]
    cursor.__enter__.return_value.execute.assert_called_once()


def test_all_null_geometries_keep_an_unknown_crs():
    connector, _ = _connector([(1, None), (2, None)])

    result = connector.execute_spatial_query("SELECT id, geometry FROM places")

    assert result.crs is None
