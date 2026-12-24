"""Regression tests for #1576 (polygon layers emitted as LINESTRING) and
#1583 (archive member escaping the temp dir / zip-bomb).

- #1576: ``feature_layers.geom_type`` must drive geometry construction, so a
  polygon (area) layer becomes a POLYGON with a closed ring, not an open line.
- #1583: ``open_swmaps`` must extract to and read from its own temp dir only;
  an absolute or ``..`` member name must never make it open an external file,
  and an archive must be bounded in member count and uncompressed size.
"""

import os
import sqlite3
import zipfile

import pytest

from siege_utilities.geo import swmaps_reader
from siege_utilities.geo.swmaps_reader import open_swmaps, read_features


def _build_db(db_path, features):
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.executescript(
            """
            CREATE TABLE features (uuid TEXT, name TEXT, layer_id TEXT);
            CREATE TABLE points (fid TEXT, seq INTEGER, lat REAL, lon REAL, elv REAL);
            CREATE TABLE feature_layers (uuid TEXT, name TEXT, group_name TEXT, geom_type TEXT);
            """
        )
        for fid, layer_id, layer_name, geom_type, coords in features:
            conn.execute("INSERT INTO features VALUES (?, ?, ?)", (fid, fid, layer_id))
            conn.execute(
                "INSERT INTO feature_layers VALUES (?, ?, ?, ?)",
                (layer_id, layer_name, "G", geom_type),
            )
            for seq, lat, lon, elv in coords:
                conn.execute(
                    "INSERT INTO points VALUES (?, ?, ?, ?, ?)", (fid, seq, lat, lon, elv)
                )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# #1576 — polygon layer must yield a POLYGON, not a LINESTRING
# ---------------------------------------------------------------------------

def test_polygon_layer_yields_polygon(tmp_path):
    pytest.importorskip("shapely")
    db = os.path.join(str(tmp_path), "parcels.sqlite")
    _build_db(db, [
        ("parcel-1", "lyr-poly", "Parcel", "polygon",
         [(0, 30.0, -97.0, None), (1, 30.0, -97.1, None),
          (2, 30.1, -97.1, None), (3, 30.1, -97.0, None)]),
    ])
    with open_swmaps(db) as archive:
        records = list(read_features(archive))
    assert len(records) == 1
    wkt = records[0]["geometry_wkt"]
    assert wkt.startswith("POLYGON"), f"expected POLYGON, got: {wkt[:40]}"
    assert "LINESTRING" not in wkt


def test_line_and_point_layers_unaffected(tmp_path):
    pytest.importorskip("shapely")
    db = os.path.join(str(tmp_path), "mix.sqlite")
    _build_db(db, [
        ("pt", "lyr-pt", "Hydrant", "point", [(0, 30.0, -97.0, None)]),
        ("ln", "lyr-ln", "Main", "linestring",
         [(0, 30.0, -97.0, None), (1, 30.1, -97.1, None)]),
    ])
    with open_swmaps(db) as archive:
        by_id = {r["feature_id"]: r for r in read_features(archive)}
    assert by_id["pt"]["geometry_wkt"].startswith("POINT")
    assert by_id["ln"]["geometry_wkt"].startswith("LINESTRING")


# ---------------------------------------------------------------------------
# #1583 — archive member must not escape the temp dir
# ---------------------------------------------------------------------------

def _swmz_with_member(archive_path, member_name, data=b"not-a-real-db"):
    with zipfile.ZipFile(archive_path, "w") as zf:
        zf.writestr(member_name, data)


@pytest.mark.parametrize("member", [
    "/etc/swmaps_victim.sqlite",          # absolute
    "../../../swmaps_victim.sqlite",      # parent traversal
    "sub/../../../evil.sqlite",           # traversal inside a subpath
])
def test_unsafe_member_never_opens_external_file(tmp_path, member):
    archive = os.path.join(str(tmp_path), "crafted.swmz")
    _swmz_with_member(archive, member)
    # Either it refuses outright, or the resolved db_path is confined to a
    # swmaps temp dir -- it must NEVER be the attacker-chosen external path.
    try:
        with open_swmaps(archive) as arch:
            db = os.path.realpath(arch.db_path)
    except ValueError:
        return  # refused -- acceptable and the behaviour this fix chooses
    victim = os.path.realpath(os.path.join("/", member.lstrip("/")))
    assert db != victim
    assert os.path.basename(os.path.dirname(db)).startswith("swmaps_") or "swmaps_" in db


def test_safe_nested_member_still_opens(tmp_path):
    # A benign member inside a subdir must still open (not over-rejected).
    archive = os.path.join(str(tmp_path), "ok.swmz")
    _swmz_with_member(archive, "export/field.sqlite")
    with open_swmaps(archive) as arch:
        assert os.path.exists(arch.db_path)
        assert arch.db_path.endswith("field.sqlite")


# ---------------------------------------------------------------------------
# #1583 — zip-bomb bounds
# ---------------------------------------------------------------------------

def test_uncompressed_size_cap(tmp_path, monkeypatch):
    archive = os.path.join(str(tmp_path), "bomb.swmz")
    _swmz_with_member(archive, "field.sqlite", data=b"x" * 2048)
    monkeypatch.setattr(swmaps_reader, "_MAX_UNCOMPRESSED_BYTES", 1024)
    with pytest.raises(ValueError, match="uncompressed size"):
        open_swmaps(archive)


def test_member_count_cap(tmp_path, monkeypatch):
    archive = os.path.join(str(tmp_path), "many.swmz")
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a.sqlite", b"x")
        zf.writestr("b.txt", b"y")
    monkeypatch.setattr(swmaps_reader, "_MAX_ARCHIVE_MEMBERS", 1)
    with pytest.raises(ValueError, match="too many members"):
        open_swmaps(archive)


# ---------------------------------------------------------------------------
# #1576 — point-less features are logged and skipped, not dropped silently
# (the INNER JOIN made the documented warning path unreachable).
# ---------------------------------------------------------------------------

def test_pointless_feature_is_logged_and_skipped(tmp_path, caplog):
    pytest.importorskip("shapely")
    db = os.path.join(str(tmp_path), "mixed.sqlite")
    _build_db(db, [
        # A feature with a layer row but NO coordinate rows.
        ("empty", "lyr-empty", "Hydrant", "point", []),
        # A normal point feature that must still come through.
        ("pt", "lyr-pt", "Hydrant", "point", [(0, 30.0, -97.0, None)]),
    ])
    with caplog.at_level("WARNING"):
        with open_swmaps(db) as archive:
            records = list(read_features(archive))
    ids = {r["feature_id"] for r in records}
    # The point-less feature is skipped (not emitted as POINT(nan nan)) ...
    assert ids == {"pt"}
    # ... and the skip is announced on the documented WARNING path.
    assert any(
        "empty" in rec.message and "no coordinate rows" in rec.message
        for rec in caplog.records
    ), "expected a WARNING naming the skipped point-less feature"


# ---------------------------------------------------------------------------
# #1576 — a path with URI metacharacters (# ? %) must open the real file,
# not be parsed as a URI fragment/query/escape.
# ---------------------------------------------------------------------------

def test_hash_in_path_opens_real_database(tmp_path):
    pytest.importorskip("shapely")
    from siege_utilities.geo import data_reception

    # '#' would terminate a raw file:... URI as a fragment, opening a
    # different (non-existent) file.
    db = os.path.join(str(tmp_path), "crew #3.db")
    _build_db(db, [
        ("pt", "lyr-pt", "Hydrant", "point", [(0, 30.0, -97.0, None)]),
    ])
    # detect_format must recognise the SWMaps fingerprint, not fall to "unknown".
    assert data_reception.detect_format(db) == "swmaps"
    # ... and reading the features must find the real row.
    with open_swmaps(db) as archive:
        records = list(read_features(archive))
    assert [r["feature_id"] for r in records] == ["pt"]


# ---------------------------------------------------------------------------
# #1576 — the read connection is closed, not leaked (a bare `with
# sqlite3.connect(...)` only commits/rolls back, it never closes).
# ---------------------------------------------------------------------------

def test_read_features_closes_its_connection(tmp_path, monkeypatch):
    pytest.importorskip("shapely")
    db = os.path.join(str(tmp_path), "leak.sqlite")
    _build_db(db, [
        ("pt", "lyr-pt", "Hydrant", "point", [(0, 30.0, -97.0, None)]),
    ])

    opened = []
    real_connect = sqlite3.connect

    def _tracking_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(swmaps_reader.sqlite3, "connect", _tracking_connect)
    with open_swmaps(db) as archive:
        list(read_features(archive))

    assert opened, "read_features did not open a connection"
    for conn in opened:
        # A closed sqlite3 connection raises ProgrammingError on use; an
        # unclosed (leaked) connection would run the query fine.
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
