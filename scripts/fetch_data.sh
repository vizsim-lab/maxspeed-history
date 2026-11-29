#!/usr/bin/env bash
# Put the published build of a region into site/data/<region>/: to work on the
# page locally without building first, and for the workflows, which append to the
# build's versions (update.yml) or deploy the page again with it (pages.yml).
# Public URLs, no key needed.
#
#   scripts/fetch_data.sh [region]      default berlin
#
# DATA_URL: where the data is published (default the GitHub Pages site's data/).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
REGION="${1:-berlin}"
uv run --quiet python -m pipeline.builds fetch "site/data/$REGION" \
    "${DATA_URL:-https://vizsim-lab.github.io/maxspeed-history/data}/$REGION/"
