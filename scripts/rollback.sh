#!/usr/bin/env bash
# Undo a memory-dir snapshot without rewriting history.
#
# Usage: rollback.sh [--repo DIR] [--steps N] [--list] [--dry-run]
#
# A rollback is a `git revert`, not a `git reset --hard`. The bad snapshot stays
# in the log and a new commit undoes it, so the audit trail survives the repair.
#
# Only commits whose every changed path is an identity file may be reverted. A
# snapshot that somehow touched anything else is refused, because reverting it
# would silently undo work nobody asked about.
#
# Exit codes: 0 ok, 1 nothing to roll back, 2 bad input, 3 unsafe, 5 conflict, 6 lock busy.

set -euo pipefail

IDENTITY_FILES=(
    SOUL.md
    USER.md
    MEMORY.md
    personality-proposals.md
    autonomy-proposals.md
    personality-critic-log.md
    autonomy-critic-log.md
    memories/SOUL.md
    memories/USER.md
    memories/MEMORY.md
)

usage() {
    cat <<'EOF'
Usage: rollback.sh [--repo DIR] [--steps N] [--list] [--dry-run]

  --repo DIR    memory dir (default: $MEMORY_DIR, then ~/.hermes)
  --steps N     how many snapshots to undo (default: 1)
  --list        show recent snapshots and exit
  --dry-run     show what would be reverted, change nothing

Exit codes: 0 ok, 1 nothing to roll back, 2 bad input, 3 unsafe, 5 conflict, 6 lock busy.
EOF
}

DIR=""
STEPS=1
LIST=0
DRY=0

while [ $# -gt 0 ]; do
    case "$1" in
        --repo)
            [ $# -ge 2 ] || { echo "error: --repo needs a value" >&2; exit 2; }
            DIR="$2"; shift 2 ;;
        --repo=*) DIR="${1#--repo=}"; shift ;;
        --steps)
            [ $# -ge 2 ] || { echo "error: --steps needs a value" >&2; exit 2; }
            STEPS="$2"; shift 2 ;;
        --steps=*) STEPS="${1#--steps=}"; shift ;;
        --list) LIST=1; shift ;;
        --dry-run) DRY=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ -z "$DIR" ]; then
    DIR="${MEMORY_DIR:-$HOME/.hermes}"
fi

if [ ! -e "$DIR" ]; then
    echo "error: memory dir does not exist: $DIR" >&2
    exit 2
fi
if [ ! -d "$DIR" ]; then
    echo "error: not a directory: $DIR" >&2
    exit 2
fi
DIR="$(cd "$DIR" && pwd -P)"

if ! git -C "$DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "error: not a git repo: $DIR" >&2
    echo "       run: scripts/init-memory-repo.sh $DIR" >&2
    exit 2
fi

TOP="$(cd "$(git -C "$DIR" rev-parse --show-toplevel)" && pwd -P)"
if [ "$TOP" != "$DIR" ]; then
    echo "error: $DIR is nested inside the git repo at $TOP" >&2
    echo "       rolling back there would touch a repo you did not name" >&2
    exit 2
fi

if ! git -C "$DIR" rev-parse --verify -q HEAD >/dev/null; then
    echo "error: no baseline commit in $DIR" >&2
    echo "       run: scripts/init-memory-repo.sh $DIR" >&2
    exit 2
fi

if [ "$LIST" -eq 1 ]; then
    echo "recent commits in $DIR (newest first):"
    git -C "$DIR" log -10 --pretty="  %h %ad %s" --date=short
    exit 0
fi

case "$STEPS" in
    ''|*[!0-9]*)
        echo "error: --steps must be a positive integer, got: $STEPS" >&2
        exit 2 ;;
esac
if [ "$STEPS" -lt 1 ]; then
    echo "error: --steps must be at least 1, got: $STEPS" >&2
    exit 2
fi

COUNT="$(git -C "$DIR" rev-list --count HEAD)"
if [ "$COUNT" -le "$STEPS" ]; then
    echo "error: only $COUNT commit(s) in $DIR; cannot roll back $STEPS" >&2
    echo "       the baseline commit is not a snapshot" >&2
    exit 1
fi

RANGE="HEAD~${STEPS}..HEAD"

mapfile -t CHANGED < <(git -C "$DIR" diff --name-only "HEAD~${STEPS}" HEAD)
OFFENDERS=()
for path in "${CHANGED[@]}"; do
    [ -n "$path" ] || continue
    ok=0
    for allowed in "${IDENTITY_FILES[@]}"; do
        if [ "$path" = "$allowed" ]; then ok=1; break; fi
    done
    [ "$ok" -eq 1 ] || OFFENDERS+=("$path")
done

if [ "${#OFFENDERS[@]}" -gt 0 ]; then
    echo "error: refusing to roll back: the commit(s) touched paths outside the identity allowlist:"
    printf '       %s\n' "${OFFENDERS[@]}"
    echo "       revert them by hand if that is really what you want"
    exit 3
fi

# Same lock as scripts/identity_lock.py. The script starts itself again under flock, so the count
# and the range above are read again once the lock is ours; -o keeps git's children from holding it.
if [ "$DRY" -eq 0 ] && [ -z "${IDENTITY_LOCKED:-}" ]; then
    export IDENTITY_LOCKED=1
    exec flock -o -w "${IDENTITY_LOCK_TIMEOUT:-60}" -E 6 "$(git -C "$DIR" rev-parse --absolute-git-dir)/identity.lock" \
        bash "${BASH_SOURCE[0]}" --repo "$DIR" --steps "$STEPS"
fi

if [ "$DRY" -eq 1 ]; then
    echo "would revert $STEPS commit(s) in $DIR:"
    git -C "$DIR" log -"$STEPS" --pretty="  %h %s"
    echo
    echo "affected files:"
    git -C "$DIR" diff --stat "HEAD~${STEPS}" HEAD | sed 's/^/  /'
    exit 0
fi

AUTHOR_NAME="${SNAPSHOT_AUTHOR_NAME:-Lucy Snapshot}"
AUTHOR_EMAIL="${SNAPSHOT_AUTHOR_EMAIL:-snapshot@localhost}"

if ! git -C "$DIR" revert --no-commit "$RANGE"; then
    git -C "$DIR" revert --abort 2>/dev/null || true
    echo "error: revert hit a conflict in $DIR; the repo is back to its previous state" >&2
    echo "       inspect with: git -C $DIR status" >&2
    exit 5
fi

git -C "$DIR" \
    -c "user.name=$AUTHOR_NAME" \
    -c "user.email=$AUTHOR_EMAIL" \
    commit -q -m "rollback: revert $STEPS snapshot(s)"

echo "rolled back $STEPS snapshot(s) in $DIR"
echo "new commit: $(git -C "$DIR" rev-parse --short HEAD)"
echo "history kept: $(git -C "$DIR" rev-list --count HEAD) commits"
