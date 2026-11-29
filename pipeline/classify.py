"""Classify each snapshot: every road with its speed limit (pipeline/maxspeed.py).

The roads are cut from the snapshot with `osmium tags-filter` and exported with
`osmium export`, keeping only the tags maxspeed.py reads. One GeoParquet per
snapshot:

    date      INTEGER   snapshot date as YYYYMMDD
    id        VARCHAR   way/<id>; way/<id>/forward and way/<id>/backward where the
                        two directions of travel have different limits
    osm_id    BIGINT
    category  VARCHAR   network and class (pipeline/legend.py): h30, n50, nunk, …
    side      VARCHAR   s for the whole way, r forward, l backward
    name      VARCHAR
    hw        VARCHAR   the highway value
    share     TINYINT   halves of the length the counts take (maxspeed.Part)
    ms        VARCHAR   the limit as the popup shows it: 30, walk, none, signals, ''
    src       VARCHAR   how OSM gives it: sign, zone, urban, rural, …, '' (maxspeed.Limit)
    cond      VARCHAR   maxspeed:conditional, '' for none
    cc        VARCHAR   class of the conditional limit where it differs, else ''
    geometry  GEOMETRY  LineString in WGS84, in OSM way direction

A direction of travel keeps the road's centreline; the map offsets it to its side.
"""

import json
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import duckdb
import numpy as np
import shapely

from . import legend, maxspeed, snapshots, tools

# A snapshot is not cut with less free space than this left (Berlin's is about
# 100 MB, Germany's up to ~4.5 GB).
MIN_FREE_BYTES = 10e9

# Ways classified and written to the database at once: bounds the memory.
CHUNK = 200_000

COLUMNS = ("id", "osm_id", "category", "side", "name", "hw", "share", "ms", "src", "cond", "cc")


def date_key(d):
    return d.year * 10000 + d.month * 100 + d.day


def export_roads(pbf, tmp):
    """The roads of a snapshot as GeoJSON lines, with only the tags that count."""
    roads = Path(tmp) / "roads.osm.pbf"
    tools.run([tools.osmium(), "tags-filter", pbf, f"w/highway={','.join(legend.highways())}",
               "-o", roads, "--overwrite", "--no-progress"])
    config = Path(tmp) / "export.json"
    config.write_text(json.dumps({
        "attributes": {"id": True},
        "linear_tags": True,
        # A closed road (a roundabout, a loop) is a line here, never an area.
        "area_tags": False,
        "include_tags": list(maxspeed.KEYS),
    }), encoding="utf-8")
    seq = Path(tmp) / "roads.geojsonseq"
    tools.run([tools.osmium(), "export", roads, "-c", config, "-f", "geojsonseq",
               "--geometry-types=linestring", "-o", seq, "--overwrite", "--no-progress"])
    return seq


def read_features(seq):
    """(way id, tags, coordinates) of every exported way."""
    with open(seq, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            feature = json.loads(line)
            geometry = feature.get("geometry") or {}
            if geometry.get("type") != "LineString":
                continue
            props = feature.get("properties") or {}
            way_id = props.pop("@id", None)
            if way_id is None:
                continue
            yield int(way_id), props, geometry["coordinates"]


def _rows(features):
    """Columns for a chunk of features: one row per part of a way."""
    cols = {name: [] for name in COLUMNS}
    # All coordinates in one array, `index` the way each belongs to; `part_of` the
    # way of each part (ways with parts numbered from 0).
    coords, index, part_of = [], [], []
    ways = 0
    for way_id, tags, line in features:
        parts = maxspeed.classify_way(tags)
        if not parts:
            continue
        g = ways
        ways += 1
        for part in parts:
            cols["id"].append(maxspeed.part_id(way_id, part.side))
            cols["osm_id"].append(way_id)
            cols["category"].append(part.category)
            cols["side"].append(part.side)
            cols["name"].append(tags.get("name"))
            cols["hw"].append(tags.get("highway"))
            cols["share"].append(part.share)
            cols["ms"].append(part.limit.value)
            cols["src"].append(part.limit.src)
            cols["cond"].append(part.limit.cond)
            cols["cc"].append(part.limit.cc)
            part_of.append(g)
        coords.extend(line)
        index.extend([g] * len(line))
    if not part_of:
        return None
    geometries = shapely.linestrings(np.asarray(coords, dtype=float), indices=np.asarray(index))
    wkb = shapely.to_wkb(geometries)
    # Each part gets the line of its way: both directions of a split way share it.
    cols["wkb"] = [wkb[g] for g in part_of]
    return cols


def _chunks(iterable, size):
    chunk = []
    for item in iterable:
        chunk.append(item)
        if len(chunk) >= size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def classify_snapshot(snapshot_date, pbf, out_path):
    """Written next to `out_path` and renamed, so a classification that is there is
    complete."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + ".part")
    with tempfile.TemporaryDirectory(prefix="classify-") as tmp:
        seq = export_roads(pbf, tmp)
        con = duckdb.connect()
        con.execute("""
            CREATE TEMP TABLE roads (id VARCHAR, osm_id BIGINT, category VARCHAR, side VARCHAR,
                name VARCHAR, hw VARCHAR, share TINYINT, ms VARCHAR, src VARCHAR, cond VARCHAR,
                cc VARCHAR, wkb BLOB)
        """)
        names = (*COLUMNS, "wkb")
        select = ", ".join(f"unnest(${i + 1}) AS {name}" for i, name in enumerate(names))
        for chunk in _chunks(read_features(seq), CHUNK):
            cols = _rows(chunk)
            if cols is not None:
                con.execute(f"INSERT INTO roads SELECT * FROM (SELECT {select})", [cols[n] for n in names])
        con.execute(f"""
            COPY (
                SELECT {date_key(snapshot_date)}::INTEGER AS date, id, osm_id, category, side, name, hw,
                       share, ms, src, cond, cc, wkb::GEOMETRY AS geometry
                FROM roads
                ORDER BY id
            ) TO '{part}' (FORMAT parquet, COMPRESSION zstd)
        """)
        rows, ids = con.execute(
            f"SELECT count(*), count(DISTINCT id) FROM read_parquet('{part}')"
        ).fetchone()
        if rows != ids:
            part.unlink()
            raise SystemExit(f"{out_path}: {rows - ids} duplicate ids — a version would be ambiguous")
    part.replace(out_path)
    print(f"  {snapshot_date}: {rows:,} roads and directions", flush=True)
    return out_path


def classify_all(snapshot_files, out_dir, force=False):
    """Classify ready-made snapshots [(date, pbf)]; reuses a result newer than its
    snapshot unless `force`."""
    out_dir = Path(out_dir)
    results = []
    for snapshot_date, pbf in snapshot_files:
        out_path = out_dir / f"{snapshot_date.isoformat()}.parquet"
        if out_path.is_file() and not force and out_path.stat().st_mtime >= Path(pbf).stat().st_mtime:
            print(f"  {snapshot_date}: reusing {out_path}", flush=True)
        else:
            classify_snapshot(snapshot_date, pbf, out_path)
        results.append((snapshot_date, out_path))
    return results


def classify_history(osh, plan, snapshot_dir, out_dir, jobs=1, force=False, keep=()):
    """Cut and classify the snapshots of a history file one at a time, deleting
    each snapshot once classified, so only `jobs` of them are on disk at once.
    `plan`: [(date, at)] (snapshots.snapshot_plan); `keep`: dates whose snapshot
    stays (the newest, for the area boundaries).

    A date with a classification is not cut again unless `force`, so after an
    interruption the same command carries on where it stopped. Newest first: the
    largest snapshot comes first, so a run shows its peak time and memory early.
    Returns [(date, parquet)], oldest first."""
    snapshot_dir, out_dir = Path(snapshot_dir), Path(out_dir)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    keep = set(keep)

    def one(snapshot_date, at):
        out = out_dir / f"{snapshot_date.isoformat()}.parquet"
        pbf = snapshot_dir / f"{snapshot_date.isoformat()}.osm.pbf"
        done = out.is_file() and not force
        if not pbf.is_file() and (not done or snapshot_date in keep):
            free = shutil.disk_usage(snapshot_dir).free
            if free < MIN_FREE_BYTES:
                raise SystemExit(f"only {free / 1e9:.0f} GB free in {snapshot_dir}: not cutting {snapshot_date}")
            snapshots.cut_snapshot(osh, at, pbf)
        if done:
            print(f"  {snapshot_date}: reusing {out}", flush=True)
        else:
            classify_snapshot(snapshot_date, pbf, out)
        if snapshot_date not in keep:
            pbf.unlink(missing_ok=True)
        return snapshot_date, out, not done

    started = time.time()
    results, made = {}, 0
    with ThreadPoolExecutor(max_workers=max(jobs, 1)) as pool:
        futures = [pool.submit(one, d, at) for d, at in sorted(plan, reverse=True)]
        try:
            for future in as_completed(futures):
                snapshot_date, out, new = future.result()
                results[snapshot_date] = out
                made += new
                minutes = (time.time() - started) / 60
                left = len(plan) - len(results)
                eta = f", about {minutes / made * left:.0f} min left" if made and left else ""
                print(f"[classify] {len(results)}/{len(plan)} done ({snapshot_date}), "
                      f"{minutes:.0f} min{eta}", flush=True)
        except BaseException:
            for future in futures:
                future.cancel()
            raise
    return sorted(results.items())
