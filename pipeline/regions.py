"""The regions the pipeline builds. Each has a folder of its own in data/ and in
site/data/, named by its slug.

    python -m pipeline.regions extract berlin      # URL of the update extract
    python -m pipeline.regions geofabrik berlin    # its id in Geofabrik's index
"""

import sys
from dataclasses import dataclass

GEOFABRIK = "https://download.geofabrik.de/"


@dataclass(frozen=True)
class Region:
    slug: str
    name: str           # in the timeline
    relation: int       # the region's own boundary in OSM
    extract: str        # Geofabrik's public extract for the quarterly updates
    # Admin levels of the areas inside the region, top down (pipeline/areas.py).
    levels: tuple = ()
    # More levels inside one of those areas: ((slug, levels), ...).
    nested: tuple = ()
    # The area the snapshots cover, for builds from before the timeline kept it
    # (`coverage`, from the history file's header): an update extract must cover it.
    coverage: tuple = None
    # The region's id in Geofabrik's index (index-v1.json), where
    # scripts/fetch_history.sh looks up its full-history file.
    geofabrik: str = None

    @property
    def extract_url(self):
        return GEOFABRIK + self.extract


REGIONS = {r.slug: r for r in (
    # Bezirke and Ortsteile.
    Region("berlin", "Berlin", 62422, "europe/germany/berlin/berlin-latest.osm.pbf",
           levels=("9", "10"), coverage=(13.08283, 52.33446, 13.762245, 52.6783), geofabrik="berlin"),
    # Länder, Kreise and kreisfreie Städte, Gemeinden; in Berlin its Bezirke and
    # Ortsteile, with the slugs they have in Berlin's own build. Not built yet: the
    # history file (12.5 GB) is too large for a GitHub runner.
    Region("germany", "Deutschland", 51477, "europe/germany/germany-latest.osm.pbf",
           levels=("4", "6", "8"), nested=(("berlin", ("9", "10")),), geofabrik="germany"),
    # Small, for trying things out: 6 Kreise, 52 Gemeinden.
    Region("saarland", "Saarland", 62372, "europe/germany/saarland/saarland-latest.osm.pbf",
           levels=("6", "8"), geofabrik="saarland"),
)}


def get(slug):
    try:
        return REGIONS[slug.lower()]
    except KeyError:
        raise SystemExit(f"unknown region {slug!r}: one of {', '.join(REGIONS)} (pipeline/regions.py)")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("extract", "geofabrik"):
        raise SystemExit(__doc__)
    region = get(sys.argv[2])
    print(region.extract_url if sys.argv[1] == "extract" else region.geofabrik)
