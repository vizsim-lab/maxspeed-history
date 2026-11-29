#!/usr/bin/env bash
# The current build of a region in site/data/<region>/, for the workflows: the
# published one from GitHub Pages (scripts/fetch_data.sh), or the one on the
# repository's `data` branch where that is at least as new (pipeline/builds.py,
# adopt). The branch is how a build made outside GitHub Actions is published
# (README, "How Berlin was built"); it holds <region>/timeline.json and
# <region>/builds/<id>/, as site/data/ does.
#
#   scripts/current_build.sh [--required] [region]     default berlin
#
# Without --required, finding no build at all is not an error (the page then goes
# out without data).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
required=
if [ "${1:-}" = "--required" ]; then
    required=1
    shift
fi
REGION="${1:-berlin}"
BRANCH="${DATA_BRANCH:-data}"
DIR="site/data/$REGION"

scripts/fetch_data.sh "$REGION" || echo "no published build of $REGION"

if git ls-remote --exit-code --heads origin "$BRANCH" >/dev/null 2>&1; then
    git fetch --quiet --depth 1 origin "$BRANCH"
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    if git archive FETCH_HEAD "$REGION" | tar -x -C "$tmp"; then
        uv run --quiet python -m pipeline.builds adopt "$DIR" "$tmp/$REGION"
    else
        echo "branch $BRANCH has no $REGION/"
    fi
fi

if build="$(uv run --quiet python -m pipeline.builds check "$DIR" 2>/dev/null)"; then
    echo "current build of $REGION: $build"
elif [ -n "$required" ]; then
    echo "no build of $REGION, neither published nor on the $BRANCH branch" >&2
    exit 1
else
    echo "no build of $REGION yet"
fi
