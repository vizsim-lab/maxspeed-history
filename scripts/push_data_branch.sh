#!/usr/bin/env bash
# Publish a build made outside the workflows: the current build of a region
# (site/data/<region>/) becomes the only commit of the repository's `data` branch,
# force-pushed. The workflows adopt it where it is at least as new as the
# published one (scripts/current_build.sh); "Run workflow" on Pages, or any push
# to main that changes the page, then publishes it. The branch can be deleted once
# the build is live: from then on the live site holds it.
#
#   scripts/push_data_branch.sh [region]      default berlin
#
# COMMIT_TRAILER: lines to end the commit message with (optional).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
REGION="${1:-berlin}"
BRANCH="${DATA_BRANCH:-data}"
DIR="site/data/$REGION"

build="$(uv run --quiet python -m pipeline.builds check "$DIR")"
last="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["snapshots"][-1]["date"])' "$DIR/timeline.json")"
remote="$(git remote get-url origin)"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/$REGION/builds"
cp "$DIR/timeline.json" "$tmp/$REGION/"
cp -r "$DIR/builds/$build" "$tmp/$REGION/builds/"
# GitHub takes no file over 100 MB.
big="$(find "$tmp" -type f -size +95M)"
if [ -n "$big" ]; then
    echo "too large for a git branch (over 95 MB): $big" >&2
    exit 1
fi

git -C "$tmp" init -q -b "$BRANCH"
git -C "$tmp" add -A
printf 'Build %s of %s, to %s\n\nMade outside the workflows; adopted by scripts/current_build.sh.\n%s' \
    "$build" "$REGION" "$last" "${COMMIT_TRAILER:+
$COMMIT_TRAILER
}" | git -C "$tmp" commit -q -F -
git -C "$tmp" -c push.negotiate=true push --force "$remote" "$BRANCH:$BRANCH"
echo "pushed build $build of $REGION (to $last) to $BRANCH"
