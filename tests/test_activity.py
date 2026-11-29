"""What changed in OSM per area and step (pipeline/areas.py: `act`, and by
category `cw` and `ch`), on hand-made snapshots: one case per row of streets,
each far from the others."""

import json
from datetime import date

import duckdb
import numpy as np
import pytest
import shapely

from pipeline import areas, legend
from pipeline.classify import date_key
from pipeline.regions import Region
from pipeline.versions import EARTH_RADIUS_M, build_versions

DATES = [date(2020, 1, 1), date(2020, 4, 1), date(2020, 7, 1), date(2020, 10, 1)]
# As pipeline/versions.py measures: metres per degree on the sphere.
M_PER_DEG = EARTH_RADIUS_M * np.pi / 180
LAT0, LON0 = 52.5, 13.4
NIGHT = "30 @ (22:00-06:00)"


def lat_of(row):
    return LAT0 + 0.01 * row


def lon_at(x, lat):
    return LON0 + x / (M_PER_DEG * np.cos(np.radians(lat)))


def line(row, north_m=0.0, x0=0.0, x1=200.0):
    """An east-west line of row `row`, `north_m` north of the row's axis, from x0 to
    x1 metres east."""
    lat = lat_of(row) + north_m / M_PER_DEG
    return f"LINESTRING({lon_at(x0, lat):.9f} {lat:.9f}, {lon_at(x1, lat):.9f} {lat:.9f})"


def s(category, wkt, name="Teststraße", share=2, cond=""):
    return {"category": category, "wkt": wkt, "name": name, "share": share, "cond": cond}


# Object id -> its state at each date, or None.
STATES = {
    # 50 -> 30 at the third snapshot: changed
    "way/10": [s("n50", line(1))] * 2 + [s("n30", line(1))] * 2,
    # a side street becomes a main road, still 30: not a change of the limit
    "way/20": [s("n30", line(2))] * 2 + [s("h30", line(2))] * 2,
    # came at the second snapshot, went at the third
    "way/30": [None] + [s("n30", line(3))] + [None] * 2,
    # the directions get limits of their own at the third snapshot: the way goes on
    # in its two directions, each counting half; the forward one changed its limit
    "way/40": [s("n50", line(4))] * 2 + [None] * 2,
    "way/40/forward": [None] * 2 + [s("n30", line(4), share=1)] * 2,
    "way/40/backward": [None] * 2 + [s("n50", line(4), share=1)] * 2,
    # split at the second snapshot: the new part came, the shortened way is an edit
    "way/50": [s("n30", line(5))] + [s("n30", line(5, 0, 0, 120))] * 3,
    "way/51": [None] + [s("n30", line(5, 0, 120, 200))] * 3,
    # renamed at the third snapshot: an edit, not counted
    "way/60": [s("h50", line(6))] * 2 + [s("h50", line(6), "Neuer Name")] * 2,
    # gone at the second snapshot and back at the fourth: went, then came
    "way/70": [s("n50", line(7))] + [None] * 2 + [s("n50", line(7))],
    # 30 at night from the third snapshot: not a change of the limit
    "way/80": [s("h50", line(8))] * 2 + [s("h50", line(8), cond=NIGHT)] * 2,
    # a limit given at the third snapshot, one taken away at the fourth
    "way/90": [s("nunk", line(9))] * 2 + [s("n30", line(9))] * 2,
    "way/91": [s("n30", line(10))] * 3 + [s("nunk", line(10))],
}


def write_snapshot(path, d, rows):
    con = duckdb.connect()
    con.execute("CREATE TABLE s (id VARCHAR, category VARCHAR, side VARCHAR, name VARCHAR, wkt VARCHAR, "
                "share TINYINT, cond VARCHAR)")
    if rows:
        con.executemany("INSERT INTO s VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"""
        COPY (
            SELECT {date_key(d)}::INTEGER AS date, id,
                   CAST(regexp_extract(id, 'way/(\\d+)', 1) AS BIGINT) AS osm_id,
                   category, side, name,
                   CASE WHEN category[1] = 'h' THEN 'primary' ELSE 'residential' END AS hw,
                   share, regexp_extract(category, '\\d+') AS ms, '' AS src, cond,
                   CASE WHEN cond <> '' THEN '30' ELSE '' END AS cc,
                   wkt::GEOMETRY AS geometry
            FROM s
        ) TO '{path}' (FORMAT parquet)
    """)


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    classified = []
    for k, d in enumerate(DATES):
        rows = []
        for obj_id, seq in STATES.items():
            if seq[k] is None:
                continue
            st = seq[k]
            side = {"forward": "r", "backward": "l"}.get(obj_id.rsplit("/", 1)[-1], "s")
            rows.append((obj_id, st["category"], side, st["name"], st["wkt"], st["share"], st["cond"]))
        path = tmp_path / f"{d.isoformat()}.parquet"
        write_snapshot(path, d, rows)
        classified.append((d, path))
    build_versions(classified, tmp_path / "versions.parquet", tmp_path / "timeline.json", region="Test")

    # The whole, and a west and an east half that cut every row at 100 m.
    south, north = lat_of(0), lat_of(11)
    middle = lon_at(100, (south + north) / 2)
    boundaries = [
        ("a3", {"boundary": "administrative", "admin_level": "4", "name": "Teststadt"},
         shapely.box(LON0 - 0.01, south, LON0 + 0.02, north)),
        ("a5", {"boundary": "administrative", "admin_level": "9", "name": "West"},
         shapely.box(LON0 - 0.01, south, middle, north)),
        ("a7", {"boundary": "administrative", "admin_level": "9", "name": "Ost"},
         shapely.box(middle, south, LON0 + 0.02, north)),
    ]
    monkeypatch.setattr(areas, "read_boundaries", lambda pbf, levels=None: boundaries)
    region = Region("test", "Teststadt", 1, "", levels=("9",))
    areas.build_areas("unused.osm.pbf", tmp_path / "versions.parquet", tmp_path / "timeline.json", tmp_path, region)
    return json.loads((tmp_path / "areas" / "_all.json").read_text())["areas"]


def activity(entry):
    """{step: (changed, came, went, tagged, untagged)} in metres."""
    return {step: tuple(round(v * 1000) for v in kinds) for step, *kinds in entry["act"]}


def test_each_step_counts_what_changed_came_and_went(bundle):
    act = activity(bundle["teststadt"])
    # Step 1: way/30 came, way/51 (the split-off part, 80 m) came, way/70 went.
    assert act[1] == (0, 200 + 80, 200, 0, 0)
    # Step 2: way/10 changed its limit, and way/40 in its forward direction (half);
    # way/30 went; way/90 got a limit. way/40's backward direction, way/20 (another
    # network), way/60 (renamed) and way/80 (a conditional limit) are not counted.
    assert act[2] == (200 + 100, 0, 200, 200, 0)
    # Step 3: way/70 came back, way/91 lost its limit.
    assert act[3] == (0, 200, 0, 0, 200)
    # Nothing starts or ends at the first snapshot.
    assert 0 not in act


def test_the_halves_add_up_to_the_whole(bundle):
    whole = activity(bundle["teststadt"])
    west, east = activity(bundle["bezirk-west"]), activity(bundle["bezirk-ost"])
    for step, kinds in whole.items():
        halves = np.add(west.get(step, (0,) * 5), east.get(step, (0,) * 5))
        assert halves == pytest.approx(kinds, abs=2)
    # Step 1: way/30 lies half in each; the split-off part (120 to 200 m) in the east.
    assert west[1][1] == 100 and east[1][1] == 100 + 80


@pytest.fixture
def groups(bundle, tmp_path):
    """The categories the bundles number (index.json `groups`)."""
    return json.loads((tmp_path / "areas" / "index.json").read_text())["groups"]


def by_category(entry, groups):
    """({(step, category): (came, went)}, {(step, from, to): changed}) in metres."""
    came_went = {(k, groups[g]): (round(c * 1000), round(w * 1000)) for k, g, c, w in entry["cw"]}
    changes = {(k, groups[f], groups[t]): round(v * 1000) for k, f, t, v in entry["ch"]}
    return came_went, changes


def test_by_category_what_came_went_and_where_it_changed_from(bundle, groups):
    came_went, changes = by_category(bundle["teststadt"], groups)
    # way/10 changed its limit; way/20 its network, which a choice of networks
    # counts; way/90 got a limit, way/91 lost one.
    assert changes == {(2, "n50", "n30"): 200 + 100, (2, "n30", "h30"): 200, (2, "nunk", "n30"): 200,
                       (3, "n30", "nunk"): 200}
    assert came_went == {
        (1, "n30"): (200 + 80, 0),  # way/30 and the split-off part of way/50 came
        (1, "n50"): (0, 200),  # way/70 went
        (2, "n30"): (0, 200),  # way/30 went
        (3, "n50"): (200, 0),  # way/70 came back
    }


@pytest.mark.parametrize("slug", ["teststadt", "bezirk-west", "bezirk-ost"])
def test_the_categories_add_up_to_act(bundle, groups, slug):
    came_went, changes = by_category(bundle[slug], groups)
    def kind(f, t):
        cf, ct = legend.class_of(f), legend.class_of(t)
        return None if cf == ct else "tagged" if cf == "unk" else "untagged" if ct == "unk" else "changed"

    for step, (changed, came, went, tagged, untagged) in activity(bundle[slug]).items():
        for name, expected in (("changed", changed), ("tagged", tagged), ("untagged", untagged)):
            found = sum(v for (k, f, t), v in changes.items() if k == step and kind(f, t) == name)
            assert found == pytest.approx(expected, abs=2), (step, name)
        assert sum(c for (k, _), (c, _w) in came_went.items() if k == step) == pytest.approx(came, abs=2)
        assert sum(w for (k, _), (_c, w) in came_went.items() if k == step) == pytest.approx(went, abs=2)


def test_the_km_and_the_conditional_limits(bundle):
    entry = bundle["teststadt"]
    km = entry["km"]
    assert km["h30"] == [0.0, 0.0, 0.2, 0.2]
    # way/10 from the third snapshot, way/40's forward direction at half, way/50 and
    # 51, way/90 from the third, way/91 until the fourth
    assert km["n30"] == [0.6, 0.8, 0.9, 0.7]
    assert km["nunk"] == [0.2, 0.2, 0.0, 0.2]
    assert entry["cond"] == {"h": [0.0, 0.0, 0.2, 0.2]}
    assert all(v >= 0 and str(v) != "-0.0" for series in km.values() for v in series)
