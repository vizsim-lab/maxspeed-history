"""A small made-up full-history file of a Berlin-like city, for the end-to-end
test and for trying the page without the real data:

    uv run python tests/synthetic.py data/synthetic.osh.pbf

A grid of streets inside a box around Mitte, with the boundary of relation 62422
(Berlin) around it, two Bezirke and four Ortsteile. Over the years the side
streets get their Tempo-30-Zone, one main road goes from 50 to 30 and back to 50
with 30 at night, another gets 30 at night, one gets a limit per direction, a
street becomes a living street, one is split, one deleted, and a node moves.
"""

import subprocess
import sys
from pathlib import Path

WEST, EAST, SOUTH, NORTH = 13.36, 13.46, 52.49, 52.54
ROWS = COLS = 6  # streets each way
POINTS = 6  # nodes along each street

START = "2013-06-01T00:00:00Z"


def esc(text):
    out = []
    for ch in str(text):
        if ch in " ,=@%\n":
            out.append(f"%{ord(ch):x}%")
        else:
            out.append(ch)
    return "".join(out)


def tags_opl(tags):
    return ",".join(f"{esc(k)}={esc(v)}" for k, v in tags.items())


class History:
    def __init__(self):
        self.nodes = {}  # id -> [(ts, visible, lon, lat)]
        self.ways = {}  # id -> [(ts, visible, tags, nodes)]
        self.relations = {}  # id -> [(ts, visible, tags, members)]

    def node(self, nid, lon, lat, ts=START):
        self.nodes.setdefault(nid, []).append((ts, True, lon, lat))

    def way(self, wid, tags, nodes, ts=START, visible=True):
        self.ways.setdefault(wid, []).append((ts, visible, dict(tags), list(nodes)))

    def change(self, wid, ts, **changes):
        """A new version of a way: tags changed (None deletes a tag)."""
        _, _, tags, nodes = self.ways[wid][-1]
        tags = dict(tags)
        for key, value in changes.items():
            key = key.replace("__", ":")
            if value is None:
                tags.pop(key, None)
            else:
                tags[key] = value
        self.way(wid, tags, nodes, ts)

    def relation(self, rid, tags, members, ts="2012-01-01T00:00:00Z"):
        self.relations.setdefault(rid, []).append((ts, True, dict(tags), list(members)))

    def opl(self):
        lines = []
        for nid in sorted(self.nodes):
            for v, (ts, visible, lon, lat) in enumerate(self.nodes[nid], 1):
                pos = f"x{lon:.7f} y{lat:.7f}" if visible else "x y"
                lines.append(f"n{nid} v{v} d{'V' if visible else 'D'} c{v} t{ts} i1 usynthetic T {pos}")
        for wid in sorted(self.ways):
            for v, (ts, visible, tags, nodes) in enumerate(self.ways[wid], 1):
                body = f"T{tags_opl(tags)} N{','.join(f'n{n}' for n in nodes)}" if visible else "T N"
                lines.append(f"w{wid} v{v} d{'V' if visible else 'D'} c{v} t{ts} i1 usynthetic {body}")
        for rid in sorted(self.relations):
            for v, (ts, visible, tags, members) in enumerate(self.relations[rid], 1):
                mem = ",".join(f"{t}{i}@{role}" for t, i, role in members)
                lines.append(f"r{rid} v{v} d{'V' if visible else 'D'} c{v} t{ts} i1 usynthetic T{tags_opl(tags)} M{mem}")
        return "\n".join(lines) + "\n"


def lon_of(c):
    return WEST + (EAST - WEST) * (c + 0.5) / COLS


def lat_of(r):
    return SOUTH + (NORTH - SOUTH) * (r + 0.5) / ROWS


def ring(h, first_node, way_id, box, ts="2012-01-01T00:00:00Z"):
    """A closed way around `box`; returns the next free node id."""
    west, south, east, north = box
    corners = [(west, south), (east, south), (east, north), (west, north)]
    ids = []
    for i, (lon, lat) in enumerate(corners):
        h.node(first_node + i, lon, lat, ts)
        ids.append(first_node + i)
    h.way(way_id, {}, ids + ids[:1], ts)
    return first_node + len(corners)


def build():
    h = History()
    # East-west streets: rows; north-south streets: columns. Node ids 1000 + ...
    ew, ns = {}, {}
    for r in range(ROWS):
        ids = []
        for p in range(POINTS):
            nid = 1000 + r * 100 + p
            lon = WEST + (EAST - WEST) * p / (POINTS - 1)
            h.node(nid, lon, lat_of(r))
            ids.append(nid)
        ew[r] = ids
    for c in range(COLS):
        ids = []
        for p in range(POINTS):
            nid = 5000 + c * 100 + p
            lat = SOUTH + (NORTH - SOUTH) * p / (POINTS - 1)
            h.node(nid, lon_of(c), lat)
            ids.append(nid)
        ns[c] = ids

    main_rows, main_cols = {1: "Leipziger Straße", 4: "Frankfurter Allee"}, {2: "Potsdamer Straße"}
    for r, ids in ew.items():
        if r in main_rows:
            h.way(100 + r, {"highway": "primary", "name": main_rows[r], "maxspeed": "50"}, ids)
        else:
            h.way(100 + r, {"highway": "residential", "name": f"Querstraße {r}"}, ids)
    for c, ids in ns.items():
        if c in main_cols:
            h.way(200 + c, {"highway": "secondary", "name": main_cols[c], "maxspeed": "50",
                            "source:maxspeed": "DE:urban"}, ids)
        else:
            h.way(200 + c, {"highway": "residential", "name": f"Längsstraße {c}"}, ids)

    # The side streets get their Tempo-30-Zone, in two campaigns.
    for wid in (100, 102, 200):
        h.change(wid, "2015-03-10T10:00:00Z", maxspeed="30", source__maxspeed="DE:zone30")
    for wid in (103, 105, 201, 203, 204, 205):
        h.change(wid, "2016-08-20T10:00:00Z", maxspeed="30", source__maxspeed="DE:zone30")
    # Tempo 30 for clean air on a main road, and back to 50 by day, 30 at night.
    h.change(101, "2018-04-15T08:00:00Z", maxspeed="30", maxspeed__type="sign")
    h.change(101, "2025-10-01T08:00:00Z", maxspeed="50", maxspeed__conditional="30 @ (22:00-06:00)")
    # 30 at night on another.
    h.change(202, "2019-06-01T08:00:00Z", maxspeed__conditional="30 @ (22:00-06:00)")
    # A living street.
    h.change(203, "2020-01-15T08:00:00Z", highway="living_street", maxspeed=None, source__maxspeed=None)
    # A limit per direction.
    h.change(104, "2021-05-05T08:00:00Z", maxspeed=None, maxspeed__forward="30", maxspeed__backward="50")
    # A split: way 205 keeps the first half, way 206 takes the rest.
    _, _, tags, nodes = h.ways[205][-1]
    h.way(205, tags, nodes[:3], "2022-02-02T08:00:00Z")
    h.way(206, tags, nodes[2:], "2022-02-02T08:00:00Z")
    # A street deleted.
    h.way(105, {}, [], "2023-09-09T08:00:00Z", visible=False)
    # A node moved: a new geometry for the ways through it, not a new limit.
    nid = ew[0][2]
    _, _, lon, lat = h.nodes[nid][-1]
    h.nodes[nid].append(("2026-03-01T08:00:00Z", True, lon + 0.0005, lat + 0.0002))

    # Boundaries: the city, two Bezirke, four Ortsteile.
    middle_lon, middle_lat = (WEST + EAST) / 2, (SOUTH + NORTH) / 2
    margin = 0.01
    city = (WEST - margin, SOUTH - margin, EAST + margin, NORTH + margin)
    halves = {"Westbezirk": (city[0], city[1], middle_lon, city[3]),
              "Ostbezirk": (middle_lon, city[1], city[2], city[3])}
    quarters = {"Nordwest": (city[0], middle_lat, middle_lon, city[3]),
                "Südwest": (city[0], city[1], middle_lon, middle_lat),
                "Nordost": (middle_lon, middle_lat, city[2], city[3]),
                "Südost": (middle_lon, city[1], city[2], middle_lat)}
    node_id, way_id = 90000, 9000
    node_id = ring(h, node_id, way_id, city)
    h.relation(62422, {"type": "boundary", "boundary": "administrative", "admin_level": "4", "name": "Berlin"},
               [("w", way_id, "outer")])
    for rid, (name, box) in enumerate(halves.items(), 70001):
        way_id += 1
        node_id = ring(h, node_id, way_id, box)
        h.relation(rid, {"type": "boundary", "boundary": "administrative", "admin_level": "9", "name": name},
                   [("w", way_id, "outer")])
    for rid, (name, box) in enumerate(quarters.items(), 71001):
        way_id += 1
        node_id = ring(h, node_id, way_id, box)
        h.relation(rid, {"type": "boundary", "boundary": "administrative", "admin_level": "10", "name": name},
                   [("w", way_id, "outer")])
    return h


def write_history(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    opl = path.with_suffix(".opl")
    opl.write_text(build().opl(), encoding="utf-8")
    # A history file: every version, with the header saying so.
    subprocess.run(["osmium", "cat", opl, "-o", path, "-f", "osh.pbf", "--overwrite",
                    "--output-header=xml_josm_upload=false"], check=True)
    opl.unlink()
    return path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(write_history(sys.argv[1]))
