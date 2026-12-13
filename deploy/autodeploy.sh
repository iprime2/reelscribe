#!/usr/bin/env bash
# Pull-based deploy: if origin/main has new commits, test them, fast-forward, restart, and roll back if the
# restarted service is not healthy. Run every 2 minutes by reelscribe-deploy.timer. Nothing connects in to
# this machine: it only fetches from GitHub.
set -euo pipefail
cd "$(dirname "$0")/.."
SERVICE="${SERVICE:-reelscribe}"
HEALTH="http://127.0.0.1:${REELSCRIBE_PORT:-8795}/health"

git fetch -q origin main
new=$(git rev-parse origin/main)
old=$(git rev-parse HEAD)
[ "$new" = "$old" ] && exit 0
bad=$(git rev-parse --git-path reelscribe-bad-commit)  # a commit that failed is not retried
[ "$new" = "$(cat "$bad" 2>/dev/null)" ] && exit 0
[ "$(git branch --show-current)" = main ] || { echo "not on main, not deploying"; exit 0; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "local changes, not deploying"; exit 0; }
git merge-base --is-ancestor "$old" "$new" || { echo "origin/main was rewritten, not deploying"; exit 0; }
# never cut off a reel that is being processed: try again on the next run
curl -fsS -m 5 "$HEALTH" | grep -q '"queue": 0' || { echo "busy, deploying later"; exit 0; }

echo "testing ${new:0:7}"
tmp=$(mktemp -d)
trap 'git worktree remove --force "$tmp" 2>/dev/null || rm -rf "$tmp"' EXIT
git worktree add -q --detach "$tmp" "$new"
if ! git diff --quiet "$old" "$new" -- requirements.txt; then
    uv pip install -q --python .venv/bin/python -r "$tmp/requirements.txt"
fi
timeout 300 .venv/bin/python "$tmp/tests/test_reelscribe.py" || { echo "tests failed, not deploying ${new:0:7}"; echo "$new" > "$bad"; exit 1; }

git merge -q --ff-only "$new"
systemctl --user restart "$SERVICE"
for _ in 1 2 3 4 5 6; do
    sleep 5
    if curl -fsS -m 5 "$HEALTH" >/dev/null; then echo "deployed ${new:0:7}"; exit 0; fi
done
echo "unhealthy after deploy, rolling back to ${old:0:7}"
git reset -q --hard "$old"
echo "$new" > "$bad"
systemctl --user restart "$SERVICE"
exit 1
