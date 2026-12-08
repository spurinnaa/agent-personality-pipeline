#!/usr/bin/env bash
# Give the memory dir a git snapshot repo.
#
# Usage: init-memory-repo.sh [DIR] [--force]
#
# DIR defaults to $AGENT_WORKSPACE_DIR, then $MEMORY_DIR, then $HOME/.hermes.
# The directory must already exist: this script never creates the place where
# SOUL.md lives.
#
# What it does, idempotently:
#   1. git init, unless DIR already has its own repo
#   2. write a deny-all .gitignore that re-allows only the identity files
#   3. make one baseline commit, adding only the identity files that exist
#
# Exit codes: 0 ok (including already-initialised), 2 bad input, 3 unsafe.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
GITIGNORE_TEMPLATE="$REPO_ROOT/config/memory-gitignore"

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
Usage: init-memory-repo.sh [DIR] [--force]

  DIR        memory directory to snapshot (default: $AGENT_WORKSPACE_DIR, then $MEMORY_DIR, then ~/.hermes)
  --force    initialise even when an enclosing repo already tracks files here

Exit codes: 0 ok, 2 bad input, 3 unsafe.
EOF
}

DIR=""
FORCE=0
for arg in "$@"; do
    case "$arg" in
        --force) FORCE=1 ;;
        -h|--help) usage; exit 0 ;;
        -*) echo "error: unknown option: $arg" >&2; exit 2 ;;
        *)
            if [ -n "$DIR" ]; then
                echo "error: more than one directory given: $DIR and $arg" >&2
                exit 2
            fi
            DIR="$arg"
            ;;
    esac
done

if [ -z "$DIR" ]; then
    if [ -n "${AGENT_WORKSPACE_DIR:-}" ]; then
        DIR="$AGENT_WORKSPACE_DIR"
    else
        DIR="${MEMORY_DIR:-$HOME/.hermes}"
    fi
fi

if [ ! -e "$DIR" ]; then
    echo "error: memory dir does not exist: $DIR" >&2
    echo "       create it first, or pass the right path" >&2
    exit 2
fi
if [ ! -d "$DIR" ]; then
    echo "error: not a directory: $DIR" >&2
    exit 2
fi

DIR="$(cd "$DIR" && pwd -P)"

if [ ! -f "$GITIGNORE_TEMPLATE" ]; then
    echo "error: missing gitignore template: $GITIGNORE_TEMPLATE" >&2
    exit 2
fi

# --- refuse to nest inside a repo that already claims these files -----------
if [ ! -d "$DIR/.git" ]; then
    if enclosing="$(git -C "$DIR" rev-parse --show-toplevel 2>/dev/null)"; then
        enclosing="$(cd "$enclosing" && pwd -P)"
        if [ "$enclosing" != "$DIR" ]; then
            # ls-files takes paths relative to the enclosing repo, not absolute.
            rel="${DIR#"$enclosing"/}"
            tracked_here="$(git -C "$enclosing" ls-files -- "$rel" | wc -l | tr -d ' ')"
            if [ "$tracked_here" -gt 0 ] && [ "$FORCE" -eq 0 ]; then
                echo "error: refusing to nest a snapshot repo." >&2
                echo "       $DIR sits inside the git repo at $enclosing," >&2
                echo "       which already tracks $tracked_here file(s) under it." >&2
                echo "       Two repos owning the same files will fight. Untrack them first," >&2
                echo "       move the memory dir, or pass --force." >&2
                exit 3
            fi
            echo "note: $DIR is nested inside the git repo at $enclosing, which tracks"
            echo "      nothing here. The snapshot repo is self-contained: its ignore"
            echo "      rule denies everything except the identity files."
        fi
    fi
fi

# --- init -------------------------------------------------------------------
if [ -d "$DIR/.git" ]; then
    echo "already a git repo: $DIR"
else
    if ! git -C "$DIR" init -q -b main 2>/dev/null; then
        git -C "$DIR" init -q
    fi
    echo "initialised snapshot repo at: $DIR"
fi

# --- ignore rules -----------------------------------------------------------
if [ -f "$DIR/.gitignore" ]; then
    echo "keeping existing .gitignore"
else
    cp "$GITIGNORE_TEMPLATE" "$DIR/.gitignore"
    echo "wrote .gitignore (deny all, identity files only)"
fi

# --- baseline commit --------------------------------------------------------
if git -C "$DIR" rev-parse --verify -q HEAD >/dev/null; then
    echo "baseline commit already exists: $(git -C "$DIR" rev-parse --short HEAD)"
else
    present=()
    for name in "${IDENTITY_FILES[@]}"; do
        [ -f "$DIR/$name" ] && present+=("$name")
    done

    git -C "$DIR" add -- .gitignore
    if [ "${#present[@]}" -gt 0 ]; then
        git -C "$DIR" add -- "${present[@]}"
    fi

    if git -C "$DIR" diff --cached --quiet; then
        echo "nothing to commit: no identity files present yet"
    else
        git -C "$DIR" \
            -c "user.name=${SNAPSHOT_AUTHOR_NAME:-Lucy Snapshot}" \
            -c "user.email=${SNAPSHOT_AUTHOR_EMAIL:-snapshot@localhost}" \
            commit -q -m "baseline: identity files"
        echo "created baseline commit: $(git -C "$DIR" rev-parse --short HEAD)"
        echo "tracked: ${present[*]:-.gitignore only}"
    fi
fi
