"""Turn per-snapshot classifications into versions with a lifespan.

An object (a way, or one direction of travel of a way) gets a new version
whenever anything the map shows of it changes between two snapshots: its
category, geometry, name, highway value, counted share, limit, the way the limit
is given, or its conditional limit. A version ends when the object disappears.
Each version is stored once, with

    f   first snapshot it appears in        (YYYYMMDD)
    t   first snapshot it no longer appears in, or 99991231 if it still exists

so the state at snapshot date D is exactly the versions with f <= D < t. The map
filters on that, which is why one tileset can serve every point in time and an
unchanged road costs one feature however many snapshots it spans.

A moved node or a new name is a new version but not a new speed limit, so each
version also carries the span of its category, for the popup:

    cf  first snapshot of the unbroken run of this category on this object
    ct  first snapshot after that run, or 99991231
    pc  category in the snapshot before the run, if the object was there
    nc  category in the snapshot after the run, if the object is there

Where the object is not there before or after its run, pc and nc come from its
other form: a way whose directions get limits of their own goes on in its
forward and backward directions, and they go on in the way when their limits are
the same again (_related).

Alongside, km per category and snapshot go to a small JSON for the timeline, and
the km with a conditional limit that differs, per network.
"""

import json
import os
import struct
import tempfile
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import shapely

from . import legend
from .classify import date_key
from .legend import drawn_categories, legend_groups

OPEN_END = 99991231
EARTH_RADIUS_M = 6_371_008.8

# What makes a version, besides the object: a change in any of these starts a new
# one (gh: a hash of the geometry). And what each version carries along, the same
# throughout because it follows from the object (osm_id, side) or the key (cc).
KEY = ("category", "gh", "name", "hw", "share", "ms", "src", "cond")
CARRIED = ("osm_id", "side", "cc")


# Versions whose lengths are computed at once: bounds the memory shapely needs.
LENGTH_CHUNK = 500_000


def _connect():
    """DuckDB with a memory cap and a folder to spill to. MAXSPEED_DUCKDB_MEMORY
    (e.g. 24GiB; default half the RAM) and MAXSPEED_DUCKDB_TEMP change them."""
    con = duckdb.connect()
    memory = os.environ.get("MAXSPEED_DUCKDB_MEMORY")
    if not memory:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        memory = f"{max(total / 2 / 2**30, 1):.0f}GiB"
    temp = os.environ.get("MAXSPEED_DUCKDB_TEMP") or str(Path(tempfile.gettempdir()) / "maxspeed-duckdb")
    con.execute(f"SET memory_limit = '{memory}'")
    con.execute(f"SET temp_directory = '{temp}'")
    return con


def counted_m(length_m, share):
    """What a version adds to the km: its length in halves (maxspeed.Part.share), so
    a road both directions use counts once, and each of its directions with a limit
    of its own, or each carriageway of a main road, counts half."""
    return np.asarray(length_m, dtype=float) * np.asarray(share, dtype=float) / 2.0


def lengths_m(wkb):
    """Great-circle length in metres of each WKB (Multi)LineString."""
    # DuckDB hands BLOBs back as bytearray; shapely wants bytes.
    return geometry_lengths_m(shapely.from_wkb(np.asarray([bytes(b) for b in wkb], dtype=object)))


def _explode(geoms):
    """Single parts of each geometry, through nested multi-parts and collections."""
    parts, index = shapely.get_parts(geoms, return_index=True)
    while True:
        nested = shapely.get_num_geometries(parts) > 1
        nested |= np.isin(shapely.get_type_id(parts), [4, 5, 6, 7])
        if not nested.any():
            return parts, index
        sub, sub_index = shapely.get_parts(parts, return_index=True)
        parts, index = sub, index[sub_index]


def geometry_lengths_m(geoms):
    """Great-circle length in metres of each geometry's lines (points count zero)."""
    geoms = np.asarray(geoms, dtype=object)
    parts, part_index = _explode(geoms)
    coords, coord_index = shapely.get_coordinates(parts, return_index=True)
    if len(coords) < 2:
        return np.zeros(len(geoms))
    lon = np.radians(coords[:, 0])
    lat = np.radians(coords[:, 1])
    same = coord_index[1:] == coord_index[:-1]
    dlat = lat[1:] - lat[:-1]
    dlon = lon[1:] - lon[:-1]
    a = np.sin(dlat / 2) ** 2 + np.cos(lat[:-1]) * np.cos(lat[1:]) * np.sin(dlon / 2) ** 2
    segment = 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))
    per_part = np.bincount(coord_index[1:][same], weights=segment[same], minlength=len(parts))
    return np.bincount(part_index, weights=per_part, minlength=len(geoms))


def _related(expr):
    """SQL: the other form of an object, for the category before and after a run.
    A way whose directions get limits of their own continues as its forward and
    backward directions (way/1 -> way/1/forward), and they continue as the way when
    the limits are the same again (way/1/forward -> way/1). A way and its directions
    never exist in the same snapshot."""
    return (f"CASE WHEN regexp_matches({expr}, '/(forward|backward)$') "
            f"THEN regexp_replace({expr}, '/(forward|backward)$', '') ELSE {expr} || '/forward' END")


def _key_sql(prefix=""):
    return ", ".join(f"{prefix}{c}" for c in KEY)


def _same_key(a, b):
    """SQL: two rows have the same key (NULL names are equal)."""
    return " AND ".join(f"{a}.{c} IS NOT DISTINCT FROM {b}.{c}" for c in KEY)


def build_versions(classified, out_parquet, timeline_json, region=None, coverage=None):
    """classified: [(date, parquet)] oldest first. Writes versions + timeline.
    `coverage`: the bounding box the snapshots cover, kept in the timeline for the
    updates to check their extract against."""
    classified = sorted(classified)
    dates = [d for d, _ in classified]
    if len(set(dates)) != len(dates):
        raise ValueError("duplicate snapshot dates")
    keys = [date_key(d) for d in dates]
    out_parquet = Path(out_parquet)
    out_parquet.parent.mkdir(parents=True, exist_ok=True)

    con = _connect()
    con.execute("CREATE TEMP TABLE snaps (k INTEGER, date INTEGER)")
    con.executemany("INSERT INTO snaps VALUES (?, ?)", list(enumerate(keys)))
    con.execute("CREATE TEMP TABLE drawn (category VARCHAR)")
    con.executemany("INSERT INTO drawn VALUES (?)", [[c] for c in sorted(drawn_categories())])

    files = [str(p) for _, p in classified]
    unknown = con.execute(
        "SELECT DISTINCT category FROM read_parquet(?) WHERE category NOT IN (SELECT category FROM drawn)",
        [files]).fetchall()
    if unknown:
        raise SystemExit(f"categories the legend does not have: {sorted(u[0] for u in unknown)} "
                         "(site/legend.json)")
    # Every object in every snapshot, but with a hash for its geometry: the
    # geometries themselves are fetched once per version at the end (`shapes`),
    # which keeps this table a fraction of the snapshots' size.
    con.execute("""
        CREATE TEMP TABLE obs AS
        SELECT s.k, c.id, c.osm_id, c.category, c.side, c.name, c.hw, c.share, c.ms, c.src, c.cond, c.cc,
               md5_number(c.geometry::BLOB) AS gh
        FROM read_parquet(?) c
        JOIN snaps s USING (date)
    """, [files])

    # Gaps and islands: within one object and key, consecutive snapshots share
    # k - row_number(); a gap or a change starts a new island.
    con.execute(f"""
        CREATE TEMP TABLE versions AS
        WITH islands AS (
            SELECT *, k - row_number() OVER (
                PARTITION BY id, {_key_sql()} ORDER BY k) AS island
            FROM obs
        ), runs AS (
            SELECT id, {_key_sql()},
                   min(k) AS k0, max(k) AS k1,
                   {", ".join(f"any_value({c}) AS {c}" for c in CARRIED)}
            FROM islands
            GROUP BY id, {_key_sql()}, island
        )
        SELECT row_number() OVER (ORDER BY r.id, r.k0)::INTEGER AS vid,
               r.id, r.osm_id, r.category, r.side, r.name, r.hw, r.share, r.ms, r.src, r.cond, r.cc,
               sf.date AS f, coalesce(st.date, {OPEN_END}) AS t,
               r.k0, r.k1
        FROM runs r
        JOIN snaps sf ON sf.k = r.k0
        LEFT JOIN snaps st ON st.k = r.k1 + 1
    """)

    # A version must never overlap another of the same object.
    overlaps = con.execute("""
        SELECT count(*) FROM versions a JOIN versions b
          ON a.id = b.id AND a.vid < b.vid AND a.k0 <= b.k1 AND b.k0 <= a.k1
    """).fetchone()[0]
    if overlaps:
        raise SystemExit(f"{overlaps} overlapping versions — an object had two states at once")

    # The same gaps and islands over (id, category) alone: how long the object kept
    # its category, whatever happened to its geometry or name meanwhile. Before and
    # after a run, the object itself or, where it is not there, its other form
    # (_related): a way that splits into its directions goes on in them.
    con.execute(f"""
        CREATE TEMP TABLE spans AS
        WITH islands AS (
            SELECT id, category, k, k - row_number() OVER (
                PARTITION BY id, category ORDER BY k) AS island
            FROM obs
        ), runs AS (
            SELECT id, category, min(k) AS c0, max(k) AS c1
            FROM islands
            GROUP BY id, category, island
        )
        SELECT v.vid, sf.date AS cf, coalesce(st.date, {OPEN_END}) AS ct,
               coalesce(prev.category, prev_rel.category) AS pc,
               coalesce(nxt.category, nxt_rel.category) AS nc
        FROM versions v
        JOIN runs r ON r.id = v.id AND r.category = v.category
                   AND r.c0 <= v.k0 AND v.k1 <= r.c1
        JOIN snaps sf ON sf.k = r.c0
        LEFT JOIN snaps st ON st.k = r.c1 + 1
        LEFT JOIN obs prev ON prev.id = v.id AND prev.k = r.c0 - 1
        LEFT JOIN obs nxt ON nxt.id = v.id AND nxt.k = r.c1 + 1
        LEFT JOIN obs prev_rel ON prev_rel.id = {_related('v.id')} AND prev_rel.k = r.c0 - 1
        LEFT JOIN obs nxt_rel ON nxt_rel.id = {_related('v.id')} AND nxt_rel.k = r.c1 + 1
    """)
    n_spans, n_distinct = con.execute("SELECT count(*), count(DISTINCT vid) FROM spans").fetchone()
    n_all = con.execute("SELECT count(*) FROM versions").fetchone()[0]
    if not n_spans == n_distinct == n_all:
        raise SystemExit(f"category spans: {n_spans} rows, {n_distinct} versions, expected {n_all}")

    # Each version's geometry, from its first snapshot (the same throughout: the
    # hash is part of what makes a version).
    con.execute("""
        CREATE TEMP TABLE shapes AS
        SELECT v.vid, c.geometry
        FROM versions v JOIN read_parquet(?) c ON c.id = v.id AND c.date = v.f
    """, [files])
    n_shapes = con.execute("SELECT count(*) FROM shapes").fetchone()[0]
    if n_shapes != n_all:
        raise SystemExit(f"geometries: {n_shapes} for {n_all} versions")

    # Rounded as stored, so the timeline sums what the file holds (and what an
    # appended snapshot later sums again).
    con.execute("CREATE TEMP TABLE lengths (vid INTEGER, length_m DOUBLE)")
    for first in range(1, n_all + 1, LENGTH_CHUNK):
        vid, wkb = con.execute(
            "SELECT vid, geometry::BLOB FROM shapes WHERE vid >= ? AND vid < ? ORDER BY vid",
            [first, first + LENGTH_CHUNK],
        ).fetchnumpy().values()
        con.execute("INSERT INTO lengths SELECT * FROM (SELECT unnest(?) AS vid, unnest(?) AS length_m)",
                    [vid.tolist(), lengths_m(wkb).round(1).tolist()])

    # The spans' columns from `spans`, length and geometry from theirs, the rest
    # from the versions.
    source = {"cf": "s", "ct": "s", "pc": "s", "nc": "s", "length_m": "l", "geometry": "g"}
    columns = ", ".join(f"{source.get(c, 'v')}.{c}" for c in VERSION_COLUMNS)
    con.execute(f"""
        COPY (
            SELECT {columns}
            FROM versions v JOIN lengths l USING (vid) JOIN spans s USING (vid) JOIN shapes g USING (vid)
            ORDER BY v.vid
        ) TO '{out_parquet}' (FORMAT parquet, COMPRESSION zstd)
    """)
    timeline = _timeline_of(con, f"read_parquet('{out_parquet}')", dates, keys, region, coverage)
    _write_json(timeline_json, timeline)

    n_versions = n_all
    n_objects = con.execute("SELECT count(DISTINCT id) FROM versions").fetchone()[0]
    print(f"  {n_versions:,} versions of {n_objects:,} objects over {len(dates)} snapshots", flush=True)
    return timeline


# Columns of the versions file, in order; append_snapshot writes the same.
VERSION_COLUMNS = ["vid", "id", "osm_id", "category", "side", "name", "hw", "share", "ms", "src", "cond", "cc",
                   "f", "t", "cf", "ct", "pc", "nc", "k0", "k1", "length_m", "geometry"]


def append_snapshot(versions_parquet, timeline_json, classified, snapshot_date):
    """Add one snapshot, newer than all before it, to the versions and the timeline.

    The result is what build_versions makes from all snapshots together, except
    for the numbering: versions keep their vid and new ones are numbered on. So
    the quarterly update needs only the versions file, not every snapshot again.
    """
    versions_parquet = Path(versions_parquet)
    timeline = json.loads(Path(timeline_json).read_text(encoding="utf-8"))
    dates = [date.fromisoformat(s["date"]) for s in timeline["snapshots"]]
    if snapshot_date <= dates[-1]:
        raise ValueError(f"{snapshot_date} is not after the last snapshot {dates[-1]}")
    dates.append(snapshot_date)
    keys = [date_key(d) for d in dates]
    kn, dn = len(dates) - 1, keys[-1]

    con = _connect()
    con.execute("CREATE TEMP TABLE drawn (category VARCHAR)")
    con.executemany("INSERT INTO drawn VALUES (?)", [[c] for c in sorted(drawn_categories())])
    con.execute("CREATE TEMP TABLE v AS SELECT * FROM read_parquet(?)", [str(versions_parquet)])
    con.execute("""
        CREATE TEMP TABLE n AS
        SELECT id, osm_id, category, side, name, hw, share, ms, src, cond, cc,
               md5(geometry::BLOB) AS gh, geometry
        FROM read_parquet(?)
    """, [str(classified)])
    unknown = con.execute("SELECT DISTINCT category FROM n WHERE category NOT IN (SELECT category FROM drawn)"
                          ).fetchall()
    if unknown:
        raise SystemExit(f"categories the legend does not have: {sorted(u[0] for u in unknown)}")
    # The versions alive in the last snapshot; at most one per object.
    con.execute(f"""
        CREATE TEMP TABLE o AS
        SELECT vid, id, category, name, hw, share, ms, src, cond, cf, pc, md5(geometry::BLOB) AS gh
        FROM v WHERE t = {OPEN_END}
    """)

    # Unchanged: the version runs on.
    con.execute(f"""
        CREATE TEMP TABLE cont AS
        SELECT o.vid, o.id FROM o JOIN n ON n.id = o.id AND {_same_key('n', 'o')}
    """)
    con.execute(f"UPDATE v SET k1 = {kn} WHERE vid IN (SELECT vid FROM cont)")
    # Changed or gone: the version ends here.
    con.execute(f"UPDATE v SET t = {dn} WHERE t = {OPEN_END} AND vid NOT IN (SELECT vid FROM cont)")
    # A category run ends where the object is gone or has another category now;
    # every version of the run learns the end and what came after: the object's
    # new category or, gone, that of its other form (_related).
    con.execute(f"""
        CREATE TEMP TABLE ended AS
        SELECT o.id, coalesce(n.category, nr.category) AS next
        FROM o
        LEFT JOIN n ON n.id = o.id
        LEFT JOIN n AS nr ON n.id IS NULL AND nr.id = {_related('o.id')}
        WHERE n.id IS NULL OR n.category <> o.category
    """)
    con.execute(f"UPDATE v SET ct = {dn}, nc = e.next FROM ended e WHERE v.id = e.id AND v.ct = {OPEN_END}")

    # New versions. A change of anything but the category keeps the run; a new
    # object takes the category before it from its other form, if that was there.
    con.execute(f"""
        CREATE TEMP TABLE added AS
        SELECT ((SELECT coalesce(max(vid), 0) FROM v) + row_number() OVER (ORDER BY n.id))::INTEGER AS vid,
               n.id, n.osm_id, n.category, n.side, n.name, n.hw, n.share, n.ms, n.src, n.cond, n.cc,
               {dn}::INTEGER AS f, {OPEN_END}::INTEGER AS t,
               CASE WHEN o.category = n.category THEN o.cf ELSE {dn} END::INTEGER AS cf,
               {OPEN_END}::INTEGER AS ct,
               CASE WHEN o.category = n.category THEN o.pc
                    WHEN o.id IS NOT NULL THEN o.category
                    ELSE orl.category END AS pc,
               NULL::VARCHAR AS nc,
               {kn}::INTEGER AS k0, {kn}::INTEGER AS k1,
               n.geometry
        FROM n
        LEFT JOIN o ON o.id = n.id
        LEFT JOIN o AS orl ON o.id IS NULL AND orl.id = {_related('n.id')}
        WHERE n.id NOT IN (SELECT id FROM cont)
    """)
    vid, wkb = con.execute("SELECT vid, geometry::BLOB FROM added ORDER BY vid").fetchnumpy().values()
    con.execute("CREATE TEMP TABLE added_lengths (vid INTEGER, length_m DOUBLE)")
    if len(vid):
        con.execute("INSERT INTO added_lengths SELECT * FROM (SELECT unnest(?) AS vid, unnest(?) AS length_m)",
                    [vid.tolist(), lengths_m(wkb).round(1).tolist()])

    columns = ", ".join(VERSION_COLUMNS)
    tmp = versions_parquet.with_suffix(".tmp.parquet")
    con.execute(f"""
        COPY (
            SELECT {columns} FROM v
            UNION ALL
            SELECT {columns} FROM added JOIN added_lengths USING (vid)
            ORDER BY vid
        ) TO '{tmp}' (FORMAT parquet, COMPRESSION zstd)
    """)
    tmp.replace(versions_parquet)

    timeline = _timeline_of(con, f"read_parquet('{versions_parquet}')", dates, keys,
                            timeline.get("region"), timeline.get("coverage"))
    _write_json(timeline_json, timeline)
    # Why versions end, for the log of the unattended update: a jump in one reason
    # (say, geometry from a differently cut extract) is easy to spot there.
    reasons = con.execute("""
        SELECT count(*) FILTER (WHERE n.id IS NULL),
               count(*) FILTER (WHERE n.category <> o.category),
               count(*) FILTER (WHERE n.category = o.category AND n.gh <> o.gh),
               count(*) FILTER (WHERE n.category = o.category AND n.gh = o.gh)
        FROM o LEFT JOIN n USING (id)
        WHERE o.vid NOT IN (SELECT vid FROM cont)
    """).fetchone()
    continued = con.execute("SELECT count(*) FROM cont").fetchone()[0]
    print(f"  {snapshot_date}: {continued:,} versions run on, {sum(reasons):,} end "
          f"(gone {reasons[0]:,}, category {reasons[1]:,}, geometry {reasons[2]:,}, "
          f"other {reasons[3]:,}), {len(vid):,} new", flush=True)
    return timeline


# The popup's dates, kept out of the tiles: one record per version id, so the page
# reads the six bytes of a clicked line with one range request.
#   cf, ct  snapshot indices (uint16; ct 0xFFFF while the run is open)
#   pc, nc  indices into the timeline's `categories` (uint8; 0xFF for none)
SPAN_RECORD = struct.Struct("<HHBB")
NO_SNAPSHOT = 0xFFFF
NO_CATEGORY = 0xFF


# The same record as a numpy type, to write millions of them at once.
SPAN_DTYPE = np.dtype([("cf", "<u2"), ("ct", "<u2"), ("pc", "u1"), ("nc", "u1")])
assert SPAN_DTYPE.itemsize == SPAN_RECORD.size


def write_spans(versions_parquet, timeline_json, out_path):
    timeline = json.loads(Path(timeline_json).read_text(encoding="utf-8"))
    keys = [s["key"] for s in timeline["snapshots"]]
    categories = timeline["categories"]
    if len(keys) >= NO_SNAPSHOT or len(categories) >= NO_CATEGORY:
        raise SystemExit("too many snapshots or categories for the popup file's records")
    con = duckdb.connect()
    con.execute("CREATE TEMP TABLE snap_index AS SELECT unnest(?) AS key, generate_subscripts(?, 1) - 1 AS i",
                [keys, keys])
    con.execute("CREATE TEMP TABLE codes AS SELECT unnest(?) AS category, generate_subscripts(?, 1) - 1 AS i",
                [categories, categories])
    vid, cf, ct, pc, nc, unknown = con.execute(f"""
        SELECT v.vid, sf.i, coalesce(st.i, {NO_SNAPSHOT}), coalesce(cp.i, {NO_CATEGORY}),
               coalesce(cn.i, {NO_CATEGORY}),
               (sf.i IS NULL OR (st.i IS NULL AND v.ct <> {OPEN_END})
                OR (cp.i IS NULL AND v.pc IS NOT NULL) OR (cn.i IS NULL AND v.nc IS NOT NULL))
        FROM read_parquet('{versions_parquet}') v
        LEFT JOIN snap_index sf ON sf.key = v.cf
        LEFT JOIN snap_index st ON st.key = v.ct
        LEFT JOIN codes cp ON cp.category = v.pc
        LEFT JOIN codes cn ON cn.category = v.nc
        ORDER BY v.vid
    """).fetchnumpy().values()
    if len(vid) and np.asarray(unknown).any():
        raise SystemExit(f"{versions_parquet}: spans with a snapshot or category the timeline does not have")
    records = np.zeros(int(vid[-1]) + 1 if len(vid) else 0, dtype=SPAN_DTYPE)
    for name, values in (("cf", cf), ("ct", ct), ("pc", pc), ("nc", nc)):
        records[name][vid] = values
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(records.tobytes())
    print(f"  {out_path}: {records.nbytes / 1e6:.1f} MB", flush=True)
    return out_path


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _timeline_of(con, source, dates, keys, region, coverage):
    """The timeline of the versions in `source` (an SQL table expression)."""
    category, cc, k0, k1, share, length = con.execute(
        f"SELECT category, cc, k0, k1, share, length_m FROM {source} ORDER BY vid").fetchnumpy().values()
    return _timeline(dates, keys, category, cc, k0, k1, counted_m(length, share), region, coverage)


def _sum_over_lifespans(row, k0, k1, length, rows, n):
    """km per row and snapshot, by a difference array over each lifespan, summed
    in a fixed order, so the same versions give the same km to the last digit
    whichever way they were numbered (full build or appended snapshots)."""
    order = np.lexsort((length, k1, k0, row))
    row, k0, k1, length = row[order], k0[order], k1[order], length[order]
    diff = np.zeros((rows, n + 1))
    np.add.at(diff, (row, k0), length)
    np.add.at(diff, (row, k1 + 1), -length)
    return np.cumsum(diff, axis=1)[:, :n] / 1000.0


def _km(values):
    # + 0.0: a category that empties sums to -0.0, which the page would print.
    return [round(float(v), 1) + 0.0 for v in values]


def _timeline(dates, keys, category, cc, k0, k1, length, region, coverage=None):
    """km per category and snapshot, and per network for the versions with a
    conditional limit that differs. `length` is what each version counts, in
    metres (counted_m)."""
    n = len(dates)
    groups = legend_groups()
    group_of = {c: i for i, g in enumerate(groups) for c in g["categories"]}
    gi = np.array([group_of[c] for c in category], dtype=np.int64)
    k0 = np.asarray(k0, dtype=np.int64)
    k1 = np.asarray(k1, dtype=np.int64)
    length = np.asarray(length, dtype=float)
    km = _sum_over_lifespans(gi, k0, k1, length, len(groups), n)

    nets = legend.network_ids()
    net_of_group = np.array([nets.index(g["net"]) for g in groups], dtype=np.int64)
    with_cond = np.array([bool(c) for c in cc], dtype=bool)
    cond_km = _sum_over_lifespans(net_of_group[gi[with_cond]], k0[with_cond], k1[with_cond],
                                  length[with_cond], len(nets), n)

    # Objects per snapshot: every object has exactly one version alive there.
    alive = np.zeros(n + 1)
    np.add.at(alive, k0, 1)
    np.add.at(alive, k1 + 1, -1)
    objects = np.cumsum(alive)[:n]

    extra = {"coverage": [float(v) for v in coverage]} if coverage else {}
    return {
        "region": region,
        **extra,
        "built": date.today().isoformat(),
        "unit": "km Straße",
        # Category codes of the popup file (write_spans), in this order.
        "categories": sorted(drawn_categories()),
        "snapshots": [{"date": d.isoformat(), "key": k} for d, k in zip(dates, keys)],
        "objects": [int(v) for v in objects],
        "groups": [{"id": g["id"], "km": _km(km[i])} for i, g in enumerate(groups)],
        "total_km": _km(km.sum(axis=0)),
        "conditional": [{"net": net, "km": _km(cond_km[i])} for i, net in enumerate(nets)],
    }
