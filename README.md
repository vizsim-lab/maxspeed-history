# maxspeed-history

How the speed limits recorded in OpenStreetMap have changed over time, on one map
with a time slider: every road coloured by its limit, at every quarter since 2014.

**Berlin first, quarterly from January 2014 to the end of the history file (23
November 2026), with numbers for Berlin, its Bezirke and Ortsteile, for main
roads, side roads or both.** Page and data are on GitHub Pages,
<https://vizsim-lab.github.io/maxspeed-history/>, and the quarterly updates run on
GitHub Actions, without a login. The first build was made once from Berlin's
history file and handed over through a branch (see
[How Berlin was built](#how-berlin-was-built)).

The architecture is that of [radinfra-history](https://github.com/vizsim-lab/radinfra-history)
(snapshots, versions with a lifespan, one set of tiles for every date, areas, the
changes in OSM step by step); the reading of the speed limit tags, the road
networks and the colours come from [vizsim/unfallkarte](https://github.com/vizsim/unfallkarte).

## How it works

```
berlin-internal.osh.pbf                 full history, with personal metadata (OSM login)
  │  osmium time-filter, every 3 months, metadata stripped, one at a time
  ▼
data/berlin/snapshots/<date>.osm.pbf    the state of OSM at a date (deleted once classified)
  │  osmium tags-filter + export, pipeline/maxspeed.py
  ▼
data/berlin/classified/<date>.parquet   the limit of every road, or of each of its directions
  │  pipeline/versions.py
  ▼                                     one build: site/data/berlin/builds/<id>/
versions.parquet                        every distinct version once, with a lifespan
  │  pipeline/areas.py (OSM boundaries)     │  manby (tippecanoe-compatible), MLT
  ▼                                         ▼
areas/index.json, areas/_all.json       tiles_far.pmtiles, tiles_lo.pmtiles, tiles.pmtiles
  km per category, snapshot and area,     z5–8, z9–11 and z12–14, for all dates
  what changed in OSM per step          spans.bin
areas.pmtiles, outline.geojson            the popup's dates, 6 bytes per version
                                        timeline.json
                                          km per category and snapshot (whole extract)
```

The regions are named in [pipeline/regions.py](pipeline/regions.py): `berlin`, and
`germany` and `saarland` for later. Every command from `versions` on makes a new
build ([pipeline/builds.py](pipeline/builds.py)); `site/data/<region>/timeline.json`
points at the current one.

**The roads.** Main roads (Hauptstraßen) are `motorway`, `trunk`, `primary`,
`secondary` and `tertiary` with their `_link`s, side roads (Nebenstraßen)
`unclassified`, `residential`, `living_street` and `road`, as in the Unfallkarte.
[site/legend.json](site/legend.json) lists them, and the speed classes with their
colours; the pipeline ([pipeline/legend.py](pipeline/legend.py)) and the page read
the same file. A category is a network and a class: `h30`, `n50`, `nunk`.

**The limit** ([pipeline/maxspeed.py](pipeline/maxspeed.py)), from German tagging
as the OSM wiki describes it:

- `maxspeed` in km/h (or mph, knots), `walk`, `none`, `signals`; the older
  `maxspeed=DE:urban` and the like too.
- How it is given, from `maxspeed:type`, `source:maxspeed`, `zone:maxspeed` and,
  weakest, `zone:traffic`: a sign, a zone (`DE:zone30`), inside a built-up area
  (`DE:urban`, 50), outside (`DE:rural`, 100), a motorway (`DE:motorway`, none). A
  road with only such a type gets the limit it implies.
- Without any of these, two limits are known because the law sets them: a living
  street (Schrittgeschwindigkeit) and a Fahrradstraße (`bicycle_road=yes`, 30).
  Every other road without a tag is "keine Angabe in OSM", drawn in pink, as in
  the Unfallkarte; most of them are 50 inside Berlin.
- `maxspeed:forward` and `:backward`: where the two directions of travel have
  different limits, each is an object of its own (`way/1/forward`), drawn on the
  side of the road its traffic drives on. A oneway road (also a motorway or a
  roundabout without the tag) takes the limit of the direction it is driven in.
- `maxspeed:conditional` ("30 @ (22:00-06:00)"): kept as tagged for the popup, and
  where its limit is in another class, drawn as dashes of that class's colour
  over the road. Their km are a series of their own, not part of the sum.

Classes: Schritt (up to 10), 20, 30, 40, 50, 60, 70, 80, 100 (90 and 100), 120 (110
and 120), 130 and more, no limit, variable, keine Angabe; a value counts in the
first class it does not exceed, and the popup shows it as tagged.

**Lengths** are road km: a road counts with its length; each of its directions with
a limit of its own counts half, and so does a oneway main road, which is mostly one
carriageway of two (Richtungsfahrbahn) and would otherwise count the road twice. A
oneway side road is a one-way street and counts whole.

**Versions instead of one tileset per date.** Consecutive snapshots are compared per
object. A new version starts whenever anything the map shows changes: category,
geometry, name, highway value, share, the limit as tagged, how it is given, the
conditional limit. It ends when the object disappears. Each version is tiled once,
with `f` (first snapshot it is part of) and `t` (first snapshot it is no longer
part of, or `99991231`), so the state at snapshot `D` is exactly `f <= D < t`. The
page keeps `D` in MapLibre's global state and every layer filters on it, so moving
the slider changes one value and loads nothing. Each version also carries the run
of its category (`cf`, `ct`, `pc`, `nc`) for the popup's "since" and "before", in
`spans.bin`, six bytes per version, read with one range request. A way whose
directions get limits of their own goes on in them, and they go on in the way when
the limits are the same again: the popup then says what the limit was before, and
the change counts as one.

**Three archives, as MapLibre Tiles**, as in radinfra-history: `tiles_far` (z5–8,
without short lines and directions), `tiles_lo` (z9–11, only what drawing needs,
equal versions merged into one feature per tile) and `tiles` (z12–14, every version
with what hover and popup need). No feature is dropped from z9 on, so nothing
flickers while scrubbing.

**Changes in OSM.** The timeline has a bar per step, counted by object from the
category runs: below, what got another limit; above, the rest, a limit given where
there was none ("Tempo nachgetragen") or taken away, and roads that came or went in
OSM. A road that only becomes a main road, a moved node or a new name are not
counted. The areas' bundles carry the same by category (`cw`, `ch`), so the page
can count any choice of classes and networks; seen from a choice, a change from a
category left out is a gain.

**Areas.** Berlin, its 12 Bezirke and 97 Ortsteile, OSM's own boundaries
(admin_level 4, 9, 10) from the newest snapshot, used for every date. A line
crossing a boundary counts with its part inside. "Ausschnitt" counts what the map
shows, from the tiles it has loaded.

## What the map shows and what it does not

- **What OSM knew, not what was signposted.** Mapping campaigns show up as jumps,
  and "keine Angabe" shrinks over the years without anything changing on the street.
  The bars separate a change of the limit from a limit added.
- An edit date is not the date a sign went up: a change is dated to the snapshot
  it first appears in, and the popup says between which two snapshots it happened.
- Real changes do show: in Berlin, Tempo 30 for clean air on main roads from April
  2018, and its lifting by day on 23 sections decided in September 2025, as far as
  mappers have followed them.
- The popup dates the limit, not the line: "since" is when this road (or this
  direction) got its current limit, whatever was edited on it later. A way that was
  split continues under new ids, so its history starts over there.

## How Berlin was built

The published build up to 23 November 2026 was made once, outside GitHub
Actions, from Geofabrik's full-history file of Berlin (`berlin-internal.osh.pbf`,
416 MB, downloaded with an OSM login):

```bash
uv run python -m pipeline all --region berlin --osh berlin-internal.osh.pbf --jobs 2
scripts/push_data_branch.sh berlin     # the build as the only commit of the `data` branch
```

[pages.yml](.github/workflows/pages.yml) took it from the `data` branch and
published it ([scripts/current_build.sh](scripts/current_build.sh): the build on
the branch wins where its last snapshot is not before the published one's). Since
then the live site holds the build; the branch is no longer needed and can be
deleted, and once the first quarterly update has added a snapshot, the workflows
pass over it anyway. The history file was deleted after the build.

Starting over works the same way, with a newer history file, other dates or a
changed classification. Without a history file at hand,
[build.yml](.github/workflows/build.yml) does it all on GitHub Actions: it
downloads the file itself (scripts/fetch_history.sh), which needs the repository
secrets `OSM_USERNAME` and `OSM_PASSWORD`, best of an OSM account kept for this.

## Data and privacy

Full-history files from Geofabrik's internal server carry user names and ids and
are only available with an OSM login. They are used for one thing: cutting the
snapshots, with `add_metadata=false`, so nothing downstream of that first step —
classifications, versions, tiles — contains any user data. The history file is
never in the repository (`.gitignore`) nor published, and is deleted once the
build is done; on GitHub Actions it stays on the runner.

Map data © OpenStreetMap contributors, [ODbL](https://www.openstreetmap.org/copyright).

## Publishing and updates

Page and data are one GitHub Pages deployment (Settings → Pages → Source: GitHub
Actions). Every workflow that deploys takes the current build first
([scripts/current_build.sh](scripts/current_build.sh)): the one on the live site,
or the one on the `data` branch where that is at least as new.

- [update.yml](.github/workflows/update.yml), on the 2nd of January, April, July
  and October: Geofabrik's public `berlin-latest.osm.pbf` (no login, no personal
  metadata), classified and appended to the current build's versions
  (`versions.parquet` is published with the build for that; the page never loads
  it), areas and tiles anew, published. It runs every month so that GitHub keeps
  the schedule of the repository alive, and does nothing in the months between.
- [pages.yml](.github/workflows/pages.yml), on a change of `site/` and by hand
  ("Run workflow"): deploys the current build again with the page as it is now;
  by hand, that publishes a build pushed to the `data` branch.
- [build.yml](.github/workflows/build.yml), by hand: the whole build on GitHub
  Actions, from a history file it downloads with the OSM login (above).
- [test.yml](.github/workflows/test.yml): the tests, on every change of the
  pipeline.

A build's id is a hash of all its files, so a path always means the same bytes
and a page never combines tiles and popup dates of two builds. A deployment keeps
the build before the current one too, for a page loaded just before the switch.

## Running it

Needs `osmium-tool` and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run python -m pipeline all --region berlin --osh berlin-internal.osh.pbf --jobs 2
uv run python scripts/serve.py         # http://127.0.0.1:8765
```

Without a history file, `scripts/fetch_data.sh berlin` downloads the published
build instead, and `uv run python tests/synthetic.py data/synthetic.osh.pbf`
writes a small made-up history of a Berlin-like city to try the whole pipeline
on. Each step also runs on its own (`snapshots`, `classify`, `versions`, `areas`,
`tiles`); classifications are reused unless `--force`, so a run that stops carries
on where it was when started again. `update --pbf <extract>` adds one newer
extract, as the workflow does. `scripts/serve.py` instead of `python -m
http.server`, because PMTiles reads byte ranges and the stock server ignores
`Range`. Tests: `uv run pytest`.

## Credits

- Architecture, pipeline and page: [radinfra-history](https://github.com/vizsim-lab/radinfra-history).
- Speed limit layers, networks and colours: [vizsim/unfallkarte](https://github.com/vizsim/unfallkarte).
- [osmium](https://osmcode.org/osmium-tool/) for snapshots and export,
  [manby](https://github.com/birkskyum/manby) for tiling, [MapLibre](https://maplibre.org/),
  [PMTiles](https://github.com/protomaps/PMTiles).
- History files and extracts: [Geofabrik](https://www.geofabrik.de/); login client for
  build.yml: [sendfile_osm_oauth_protector](https://github.com/geofabrik/sendfile_osm_oauth_protector).
- Version history links go to [OSM Deep History](https://osmlab.github.io/osm-deep-history/).
