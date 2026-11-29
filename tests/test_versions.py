"""Versions and the timeline, on hand-made classified snapshots."""

import json
import shutil
import subprocess
from datetime import date

import duckdb
import pytest

from pipeline import legend, snapshots
from pipeline.classify import date_key
from pipeline.legend import drawn_categories, legend_groups
from pipeline.versions import (
    NO_CATEGORY, NO_SNAPSHOT, OPEN_END, SPAN_RECORD,
    append_snapshot, build_versions, lengths_m, write_spans,
)

DATES = [date(2020, 1, 1), date(2020, 4, 1), date(2020, 7, 1), date(2020, 10, 1)]
LINE_A = "LINESTRING(13.40 52.50, 13.41 52.50)"
LINE_B = "LINESTRING(13.40 52.51, 13.41 52.51)"
NIGHT = "30 @ (22:00-06:00)"


def write_snapshot(path, d, rows):
    """rows: (id, category, side, name, wkt, share, ms, src, cond, cc, hw)"""
    con = duckdb.connect()
    con.execute("CREATE TABLE s (id VARCHAR, category VARCHAR, side VARCHAR, name VARCHAR, wkt VARCHAR, "
                "share TINYINT, ms VARCHAR, src VARCHAR, cond VARCHAR, cc VARCHAR, hw VARCHAR)")
    if rows:
        con.executemany("INSERT INTO s VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"""
        COPY (
            SELECT {date_key(d)}::INTEGER AS date, id,
                   CAST(regexp_extract(id, 'way/(\\d+)', 1) AS BIGINT) AS osm_id,
                   category, side, name, hw, share, ms, src, cond, cc, wkt::GEOMETRY AS geometry
            FROM s
        ) TO '{path}' (FORMAT parquet)
    """)


def state(category, wkt, **more):
    """One object in one snapshot; the limit follows from the category."""
    cls = legend.class_of(category)
    return {"category": category, "wkt": wkt, "share": 2, "ms": cls, "src": "", "cond": "", "cc": "",
            "hw": "primary" if category.startswith("h") else "residential", **more}


@pytest.fixture
def history(tmp_path):
    states = {
        # unchanged throughout
        "way/1": [state("n30", LINE_A)] * 4,
        # one direction of a road: 50, then 30 from the third snapshot
        "way/2/forward": [state("h50", LINE_B, share=1)] * 2 + [state("h30", LINE_B, share=1)] * 2,
        # gone in the second snapshot, back in the fourth
        "way/3": [state("n50", LINE_A), None, None, state("n50", LINE_A)],
        # geometry change at the second snapshot, removed at the last
        "way/4": [state("n30", LINE_A), state("n30", LINE_B), state("n30", LINE_B), None],
        # tagged as a Tempo-30-Zone from the third: a new version, the same run
        "way/5": [state("n30", LINE_B)] * 2 + [state("n30", LINE_B, src="zone")] * 2,
        # oneway from the third snapshot: one carriageway of two counts half
        "way/6": [state("h50", LINE_B)] * 2 + [state("h50", LINE_B, share=1)] * 2,
        # 30 at night from the second snapshot
        "way/7": [state("h50", LINE_A)] + [state("h50", LINE_A, cond=NIGHT, cc="30")] * 3,
        # the road is a main road from the third snapshot: a new run, the same speed
        "way/8": [state("n30", LINE_A)] * 2 + [state("h30", LINE_A, hw="tertiary")] * 2,
    }
    classified = []
    for k, d in enumerate(DATES):
        rows = []
        for obj_id, seq in states.items():
            s = seq[k]
            if s is None:
                continue
            side = "r" if obj_id.endswith("/forward") else "s"
            rows.append((obj_id, s["category"], side, "Teststraße", s["wkt"], s["share"], s["ms"], s["src"],
                         s["cond"], s["cc"], s["hw"]))
        path = tmp_path / f"{d.isoformat()}.parquet"
        write_snapshot(path, d, rows)
        classified.append((d, path))
    return classified


def versions_of(path):
    con = duckdb.connect()
    return con.execute(
        f"SELECT id, category, f, t FROM read_parquet('{path}') ORDER BY id, f"
    ).fetchall()


def test_versions(history, tmp_path):
    out = tmp_path / "versions.parquet"
    build_versions(history, out, tmp_path / "timeline.json", region="Test")
    k = [date_key(d) for d in DATES]
    assert versions_of(out) == [
        ("way/1", "n30", k[0], OPEN_END),
        ("way/2/forward", "h50", k[0], k[2]),
        ("way/2/forward", "h30", k[2], OPEN_END),
        ("way/3", "n50", k[0], k[1]),
        ("way/3", "n50", k[3], OPEN_END),
        ("way/4", "n30", k[0], k[1]),
        ("way/4", "n30", k[1], k[3]),
        ("way/5", "n30", k[0], k[2]),
        ("way/5", "n30", k[2], OPEN_END),
        ("way/6", "h50", k[0], k[2]),
        ("way/6", "h50", k[2], OPEN_END),
        ("way/7", "h50", k[0], k[1]),
        ("way/7", "h50", k[1], OPEN_END),
        ("way/8", "n30", k[0], k[2]),
        ("way/8", "h30", k[2], OPEN_END),
    ]


CONTENT = ("id, osm_id, category, side, name, hw, share, ms, src, cond, cc, f, t, cf, ct, pc, nc, k0, k1, "
           "length_m, md5(geometry::BLOB)")


def content_of(path):
    return duckdb.connect().execute(
        f"SELECT {CONTENT} FROM read_parquet('{path}') ORDER BY id, k0"
    ).fetchall()


@pytest.mark.parametrize("start", [1, 2, 3])
def test_append_matches_full_build(history, tmp_path, start):
    """Snapshots added one by one give what a build from all of them gives."""
    full, full_timeline = tmp_path / "full.parquet", tmp_path / "full.json"
    build_versions(history, full, full_timeline, region="Test")
    inc, inc_timeline = tmp_path / "inc.parquet", tmp_path / "inc.json"
    build_versions(history[:start], inc, inc_timeline, region="Test")
    before = duckdb.connect().execute(f"SELECT vid, id, k0 FROM read_parquet('{inc}')").fetchall()

    for d, path in history[start:]:
        append_snapshot(inc, inc_timeline, path, d)

    assert content_of(inc) == content_of(full)
    assert json.loads(inc_timeline.read_text()) == json.loads(full_timeline.read_text())
    # Versions keep their numbers; new ones are numbered on.
    after = set(duckdb.connect().execute(f"SELECT vid, id, k0 FROM read_parquet('{inc}')").fetchall())
    assert set(before) <= after
    vids = [v for v, _, _ in after]
    assert len(vids) == len(set(vids))


def test_append_refuses_an_older_snapshot(history, tmp_path):
    out, timeline = tmp_path / "v.parquet", tmp_path / "t.json"
    build_versions(history, out, timeline)
    with pytest.raises(ValueError):
        append_snapshot(out, timeline, history[-1][1], DATES[-1])


def test_unknown_category_fails(history, tmp_path):
    bad = tmp_path / "bad.parquet"
    write_snapshot(bad, date(2021, 1, 1), [("way/9", "x30", "s", None, LINE_A, 2, "30", "", "", "", "primary")])
    with pytest.raises(SystemExit, match="x30"):
        build_versions([*history, (date(2021, 1, 1), bad)], tmp_path / "v.parquet", tmp_path / "t.json")


def test_category_spans(history, tmp_path):
    """cf/ct date the category, not the version: other changes do not count."""
    out = tmp_path / "versions.parquet"
    build_versions(history, out, tmp_path / "timeline.json")
    k = [date_key(d) for d in DATES]
    rows = duckdb.connect().execute(
        f"SELECT id, f, cf, ct, pc, nc FROM read_parquet('{out}') ORDER BY id, f"
    ).fetchall()
    assert rows == [
        ("way/1", k[0], k[0], OPEN_END, None, None),
        ("way/2/forward", k[0], k[0], k[2], None, "h30"),
        ("way/2/forward", k[2], k[2], OPEN_END, "h50", None),
        # gone and back: two runs, nothing in between
        ("way/3", k[0], k[0], k[1], None, None),
        ("way/3", k[3], k[3], OPEN_END, None, None),
        # the geometry change at k[1] starts a version but not a run
        ("way/4", k[0], k[0], k[3], None, None),
        ("way/4", k[1], k[0], k[3], None, None),
        # so do the zone, the oneway and the conditional limit
        ("way/5", k[0], k[0], OPEN_END, None, None),
        ("way/5", k[2], k[0], OPEN_END, None, None),
        ("way/6", k[0], k[0], OPEN_END, None, None),
        ("way/6", k[2], k[0], OPEN_END, None, None),
        ("way/7", k[0], k[0], OPEN_END, None, None),
        ("way/7", k[1], k[0], OPEN_END, None, None),
        # another network is another category
        ("way/8", k[0], k[0], k[2], None, "h30"),
        ("way/8", k[2], k[2], OPEN_END, "n30", None),
    ]


def test_state_at_each_date_matches_snapshot(history, tmp_path):
    """f <= D < t must reproduce every snapshot exactly."""
    out = tmp_path / "versions.parquet"
    build_versions(history, out, tmp_path / "timeline.json")
    con = duckdb.connect()
    columns = "id, category, name, hw, share, ms, src, cond, cc, md5(geometry::BLOB)"
    for d, path in history:
        key = date_key(d)
        expected = con.execute(f"SELECT {columns} FROM read_parquet('{path}') ORDER BY id").fetchall()
        got = con.execute(
            f"SELECT {columns} FROM read_parquet('{out}') WHERE f <= {key} AND t > {key} ORDER BY id"
        ).fetchall()
        assert got == expected, d


def km_of(wkt, share=2):
    """What one version of this line counts in the timeline, in km."""
    wkb = duckdb.connect().execute(f"SELECT '{wkt}'::GEOMETRY::BLOB").fetchone()[0]
    return round(float(lengths_m([wkb])[0]), 1) * share / 2 / 1000


def test_timeline(history, tmp_path):
    timeline_path = tmp_path / "timeline.json"
    build_versions(history, tmp_path / "versions.parquet", timeline_path)
    timeline = json.loads(timeline_path.read_text())
    assert [s["date"] for s in timeline["snapshots"]] == [d.isoformat() for d in DATES]
    assert [g["id"] for g in timeline["groups"]] == legend.categories()
    km = {g["id"]: g["km"] for g in timeline["groups"]}
    a, b = km_of(LINE_A), km_of(LINE_B)
    half_b = km_of(LINE_B, 1)
    assert a == pytest.approx(0.68, abs=0.01)  # 0.01° of longitude at 52.5° N
    r = lambda values: [round(v, 1) for v in values]  # noqa: E731
    assert km["n30"] == r([a + a + b + a, a + b + b + a, a + b + b, a + b])
    assert km["n50"] == r([a, 0, 0, a])
    # way/2 forward (half) and way/6 (whole, then one carriageway), way/7
    assert km["h50"] == r([half_b + b + a, half_b + b + a, half_b + a, half_b + a])
    assert km["h30"] == r([0, 0, half_b + a, half_b + a])
    assert sum(1 for v in km.values() if any(v)) == 4
    assert timeline["total_km"] == pytest.approx([sum(v[i] for v in km.values()) for i in range(4)], abs=0.15)
    cond = {c["net"]: c["km"] for c in timeline["conditional"]}
    assert cond["h"] == r([0, a, a, a])
    assert cond["n"] == [0, 0, 0, 0]
    assert timeline["objects"] == [8, 7, 7, 7]
    assert timeline["unit"] == "km Straße"


def test_spans_file(history, tmp_path):
    """The popup file holds every version's category span at offset vid * 6."""
    out, timeline_path, spans = tmp_path / "v.parquet", tmp_path / "t.json", tmp_path / "spans.bin"
    build_versions(history, out, timeline_path)
    write_spans(out, timeline_path, spans)
    timeline = json.loads(timeline_path.read_text())
    keys = [s["key"] for s in timeline["snapshots"]]
    categories = timeline["categories"]
    rows = duckdb.connect().execute(
        f"SELECT vid, cf, ct, pc, nc FROM read_parquet('{out}') ORDER BY vid"
    ).fetchall()
    data = spans.read_bytes()
    assert len(data) == (rows[-1][0] + 1) * SPAN_RECORD.size
    assert any(pc for *_, pc, _ in rows) and any(nc for *_, nc in rows)
    for vid, cf, ct, pc, nc in rows:
        i_cf, i_ct, i_pc, i_nc = SPAN_RECORD.unpack_from(data, vid * SPAN_RECORD.size)
        assert keys[i_cf] == cf
        assert (OPEN_END if i_ct == NO_SNAPSHOT else keys[i_ct]) == ct
        assert (None if i_pc == NO_CATEGORY else categories[i_pc]) == pc
        assert (None if i_nc == NO_CATEGORY else categories[i_nc]) == nc


def test_legend():
    assert len(legend_groups()) == len(legend.network_ids()) * len(legend.class_ids())
    assert drawn_categories() == set(legend.categories())
    assert len(drawn_categories()) < NO_CATEGORY
    assert legend.network_of("primary") == "h"
    assert legend.network_of("residential") == "n"
    assert legend.network_of("service") is None


def test_regular_dates():
    assert snapshots.regular_dates(date(2020, 1, 1), date(2020, 12, 31), 3) == [
        date(2020, 1, 1), date(2020, 4, 1), date(2020, 7, 1), date(2020, 10, 1)]
    assert snapshots.regular_dates(date(2020, 1, 15), date(2020, 6, 1), 2) == [
        date(2020, 2, 1), date(2020, 4, 1), date(2020, 6, 1)]


def test_date_from_filename():
    assert snapshots.date_from_filename("data/2021-07-01.osm.pbf") == date(2021, 7, 1)
    assert snapshots.date_from_filename("berlin-210101.osm.pbf") == date(2021, 1, 1)
    with pytest.raises(ValueError):
        snapshots.date_from_filename("berlin-latest.osm.pbf")


@pytest.mark.skipif(shutil.which("osmium") is None, reason="needs osmium-tool")
def test_edited_since(tmp_path):
    opl = tmp_path / "t.opl"
    opl.write_text(
        "n1 v1 dV c0 t2026-01-01T00:00:00Z i0 u T x13.4 y52.5\n"
        "n2 v1 dV c0 t2026-01-01T00:00:00Z i0 u T x13.41 y52.5\n"
        "w1 v2 dV c0 t2026-11-12T10:00:00Z i0 u Thighway=residential Nn1,n2\n"
        "w2 v1 dV c0 t2026-10-01T08:00:00Z i0 u Thighway=residential Nn1,n2\n"
    )
    pbf = tmp_path / "t.osm.pbf"
    subprocess.run(["osmium", "cat", opl, "-o", pbf], check=True)
    since = date(2026, 11, 9)
    assert snapshots.edited_since(pbf, [1, 2, 3], since) == 1  # way 3 is not in the file
    assert snapshots.edited_since(pbf, [], since) == 0
    # Snapshots cut from a history file carry no timestamps.
    bare = tmp_path / "bare.osm.pbf"
    subprocess.run(["osmium", "cat", pbf, "-o", bare, "-f", "pbf,add_metadata=false"], check=True)
    assert snapshots.edited_since(bare, [1, 2], since) is None


def test_coverage_stays_with_the_timeline(history, tmp_path):
    """The area the snapshots cover, for the updates to check their extract against."""
    out, timeline = tmp_path / "v.parquet", tmp_path / "t.json"
    build_versions(history[:2], out, timeline, coverage=(13.0, 52.3, 13.8, 52.7))
    assert json.loads(timeline.read_text())["coverage"] == [13.0, 52.3, 13.8, 52.7]
    for d, path in history[2:]:
        append_snapshot(out, timeline, path, d)
    assert json.loads(timeline.read_text())["coverage"] == [13.0, 52.3, 13.8, 52.7]
    build_versions(history, out, timeline)
    assert "coverage" not in json.loads(timeline.read_text())


@pytest.fixture
def directions(tmp_path):
    """A way that splits into its directions, and two directions that merge."""
    states = {
        "way/9": [state("h50", LINE_A)] * 2 + [None] * 2,
        "way/9/forward": [None] * 2 + [state("h30", LINE_A, share=1)] * 2,
        "way/9/backward": [None] * 2 + [state("h50", LINE_A, share=1)] * 2,
        "way/10/forward": [state("n30", LINE_B, share=1)] * 2 + [None] * 2,
        "way/10/backward": [state("n50", LINE_B, share=1)] * 2 + [None] * 2,
        "way/10": [None] * 2 + [state("n30", LINE_B)] * 2,
    }
    classified = []
    for k, d in enumerate(DATES):
        rows = []
        for obj_id, seq in states.items():
            s = seq[k]
            if s is None:
                continue
            side = {"forward": "r", "backward": "l"}.get(obj_id.rsplit("/", 1)[-1], "s")
            rows.append((obj_id, s["category"], side, None, s["wkt"], s["share"], s["ms"], s["src"],
                         s["cond"], s["cc"], s["hw"]))
        path = tmp_path / f"d-{d.isoformat()}.parquet"
        write_snapshot(path, d, rows)
        classified.append((d, path))
    return classified


def test_a_way_goes_on_in_its_directions(directions, tmp_path):
    out = tmp_path / "versions.parquet"
    build_versions(directions, out, tmp_path / "timeline.json")
    k = [date_key(d) for d in DATES]
    rows = duckdb.connect().execute(
        f"SELECT id, cf, ct, pc, nc FROM read_parquet('{out}') ORDER BY id, f"
    ).fetchall()
    assert rows == [
        ("way/10", k[2], OPEN_END, "n30", None),
        ("way/10/backward", k[0], k[2], None, "n30"),
        ("way/10/forward", k[0], k[2], None, "n30"),
        ("way/9", k[0], k[2], None, "h30"),
        ("way/9/backward", k[2], OPEN_END, "h50", None),
        ("way/9/forward", k[2], OPEN_END, "h50", None),
    ]


@pytest.mark.parametrize("start", [1, 2, 3])
def test_directions_append_as_a_full_build(directions, tmp_path, start):
    full, full_timeline = tmp_path / "full.parquet", tmp_path / "full.json"
    build_versions(directions, full, full_timeline)
    inc, inc_timeline = tmp_path / "inc.parquet", tmp_path / "inc.json"
    build_versions(directions[:start], inc, inc_timeline)
    for d, path in directions[start:]:
        append_snapshot(inc, inc_timeline, path, d)
    assert content_of(inc) == content_of(full)
    assert json.loads(inc_timeline.read_text()) == json.loads(full_timeline.read_text())
