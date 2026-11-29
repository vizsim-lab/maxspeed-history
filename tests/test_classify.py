"""A snapshot, cut down to its roads and classified (pipeline/classify.py)."""

import shutil
import subprocess
from datetime import date

import duckdb
import pytest
import shapely

from pipeline import classify

pytestmark = pytest.mark.skipif(shutil.which("osmium") is None, reason="needs osmium-tool")

OPL = """\
n1 v1 x13.40 y52.50
n2 v1 x13.41 y52.50
n3 v1 x13.41 y52.51
n4 v1 x13.40 y52.51 Thighway=traffic_signals
w10 v1 Thighway=residential,maxspeed=30,source:maxspeed=DE:zone30,name=Teststraße,oneway=yes Nn1,n2
w11 v1 Thighway=primary,junction=roundabout,maxspeed=50 Nn1,n2,n3,n4,n1
w12 v1 Thighway=secondary,maxspeed=50,maxspeed:forward=30,maxspeed:conditional=30%20%%40%%20%(22:00-06:00) Nn2,n3
w13 v1 Thighway=footway,maxspeed=30 Nn2,n3
w14 v1 Tbuilding=yes Nn1,n2,n3,n1
w15 v1 Thighway=living_street Nn3,n4
"""


def write_pbf(tmp_path, opl=OPL):
    source = tmp_path / "snap.opl"
    source.write_text(opl, encoding="utf-8")
    pbf = tmp_path / "snap.osm.pbf"
    subprocess.run(["osmium", "cat", source, "-o", pbf, "--overwrite"], check=True)
    return pbf


def test_roads_with_their_limits(tmp_path):
    out = classify.classify_snapshot(date(2024, 1, 1), write_pbf(tmp_path), tmp_path / "c.parquet")
    rows = [(*row[:-1], shapely.get_num_points(shapely.from_wkb(bytes(row[-1]))))
            for row in duckdb.connect().execute(f"""
                SELECT date, id, osm_id, category, side, name, hw, share, ms, src, cond, cc, geometry::BLOB
                FROM read_parquet('{out}') ORDER BY id
            """).fetchall()]
    assert rows == [
        (20240101, "way/10", 10, "n30", "s", "Teststraße", "residential", 2, "30", "zone", "", "", 2),
        (20240101, "way/11", 11, "h50", "s", None, "primary", 1, "50", "", "", "", 5),
        (20240101, "way/12/backward", 12, "h50", "l", None, "secondary", 1, "50", "",
         "30 @ (22:00-06:00)", "30", 2),
        (20240101, "way/12/forward", 12, "h30", "r", None, "secondary", 1, "30", "", "30 @ (22:00-06:00)", "", 2),
        (20240101, "way/15", 15, "n10", "s", None, "living_street", 2, "walk", "living_street", "", "", 2),
    ]


def test_geometry_is_geoparquet(tmp_path):
    out = classify.classify_snapshot(date(2024, 1, 1), write_pbf(tmp_path), tmp_path / "c.parquet")
    con = duckdb.connect()
    meta = {bytes(k).decode(): bytes(v).decode()
            for k, v in con.execute(f"SELECT key, value FROM parquet_kv_metadata('{out}')").fetchall()}
    assert '"primary_column":"geometry"' in meta["geo"]
    wkb = con.execute(f"SELECT geometry::BLOB FROM read_parquet('{out}') WHERE id = 'way/10'").fetchone()[0]
    assert shapely.from_wkb(bytes(wkb)).wkt == "LINESTRING (13.4 52.5, 13.41 52.5)"


def test_no_roads(tmp_path):
    pbf = write_pbf(tmp_path, "n1 v1 x13.40 y52.50\nn2 v1 x13.41 y52.50\nw1 v1 Thighway=footway Nn1,n2\n")
    out = classify.classify_snapshot(date(2024, 1, 1), pbf, tmp_path / "c.parquet")
    assert duckdb.connect().execute(f"SELECT count(*) FROM read_parquet('{out}')").fetchone()[0] == 0
