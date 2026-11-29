#!/usr/bin/env bash
# Download a region's full-history file from Geofabrik's internal server. It
# carries user names and ids, so it needs an OpenStreetMap login: OSM_USERNAME and
# OSM_PASSWORD from the environment (the build workflow's secrets; best a separate
# OSM account just for this). The file stays in data/, which is never committed
# nor published; the snapshots cut from it have no metadata (pipeline/snapshots.py).
#
#   scripts/fetch_history.sh [region] [output]   default berlin, data/<region>-internal.osh.pbf
#
# The URL is the region's `history` link in Geofabrik's public index, so a change
# of their folders does not break it. The login is Geofabrik's own client
# (sendfile_osm_oauth_protector, oauth_cookie_client.py), pinned to a commit; it
# fills in OSM's login form, and its cookie is good for 48 hours.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
REGION="${1:-berlin}"
OUT="${2:-data/$REGION-internal.osh.pbf}"
CLIENT_COMMIT=0f78a91e486738c23bb9b044b3d67109426c5b19
CLIENT_URL="https://raw.githubusercontent.com/geofabrik/sendfile_osm_oauth_protector/$CLIENT_COMMIT/oauth_cookie_client.py"
INDEX_URL="https://download.geofabrik.de/index-v1-nogeom.json"

if [ -z "${OSM_USERNAME:-}" ] || [ -z "${OSM_PASSWORD:-}" ]; then
    echo "no OSM login: set OSM_USERNAME and OSM_PASSWORD (repository secrets for the workflow)" >&2
    exit 1
fi

id="$(uv run --quiet python -m pipeline.regions geofabrik "$REGION")"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# The history link from the index; if it has none, the internal twin of the
# public extract's link (…/berlin-latest.osm.pbf -> osm-internal …/berlin-internal.osh.pbf).
curl -fsSL --retry 3 -o "$tmp/index.json" "$INDEX_URL"
url="$(python3 - "$tmp/index.json" "$id" <<'PY'
import json, sys
index, wanted = json.load(open(sys.argv[1], encoding="utf-8")), sys.argv[2]
for feature in index["features"]:
    props = feature["properties"]
    if props.get("id") == wanted:
        urls = props.get("urls", {})
        url = urls.get("history") or urls.get("pbf", "").replace(
            "//download.geofabrik.de/", "//osm-internal.download.geofabrik.de/").replace(
            "-latest.osm.pbf", "-internal.osh.pbf")
        print(url)
        break
PY
)"
if [ -z "$url" ]; then
    echo "$id: not in Geofabrik's index" >&2
    exit 1
fi
echo "history file: $url"

curl -fsSL --retry 3 -o "$tmp/oauth_cookie_client.py" "$CLIENT_URL"
# The password goes through a file only the runner can read, not the command line.
umask 077
python3 - "$tmp/settings.json" <<'PY'
import json, os, sys
json.dump({
    "user": os.environ["OSM_USERNAME"],
    "password": os.environ["OSM_PASSWORD"],
    "osm_host": "https://www.openstreetmap.org",
    "consumer_url": "https://osm-internal.download.geofabrik.de/get_cookie",
}, open(sys.argv[1], "w", encoding="utf-8"))
PY
uv run --quiet --no-project --with requests python "$tmp/oauth_cookie_client.py" \
    -s "$tmp/settings.json" -o "$tmp/cookie.txt" --log-level WARNING
rm -f "$tmp/settings.json"

mkdir -p "$(dirname "$OUT")"
curl -fL --retry 3 --progress-bar -b "$(cut -d ';' -f 1 "$tmp/cookie.txt")" -o "$OUT.part" "$url"
mv "$OUT.part" "$OUT"
osmium fileinfo "$OUT"
