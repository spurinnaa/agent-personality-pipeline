#!/bin/bash
# Pin the immutable-section hashes of a soul document to a root-owned baseline.
#
# This is the only path that can write a baseline. scripts/soul-integrity-check.py
# is read-only on purpose: if the agent could re-pin hashes after editing a
# protected section, the check would prove nothing.
#
# Usage:
#   sudo ./scripts/install-soul-baseline.sh                       # pins baseline from identity-paths.yaml
#   sudo ./scripts/install-soul-baseline.sh /path/to/SOUL.md      # pins a live soul file
#
# After installing, verify with:
#   python3 scripts/soul-integrity-check.py --soul <same file>

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IDENTITY_PATHS_CONFIG="$REPO_ROOT/config/identity-paths.yaml"

# Load baseline path from config (default to artifacts/soul-template.md)
if [ -f "$IDENTITY_PATHS_CONFIG" ]; then
    BASELINE_SOUL_REL=$(jq -r '.baseline_soul_path // "artifacts/soul-template.md"' "$IDENTITY_PATHS_CONFIG")
else
    BASELINE_SOUL_REL="artifacts/soul-template.md"
fi

DEFAULT_SOUL="$REPO_ROOT/$BASELINE_SOUL_REL"
SOUL="${1:-$DEFAULT_SOUL}"
CHECKER="$REPO_ROOT/scripts/soul-integrity-check.py"

# Outside the repository, and outside the agent's home: the agent runs as a
# normal user and must not be able to rewrite the thing that judges it.
DEST_DIR="/var/lib/agent-personality-pipeline"
DEST="$DEST_DIR/soul-baseline.json"

if [ "$(id -u)" -ne 0 ]; then
    echo "error: must run as root (this is the point — the agent cannot pin its own edits)" >&2
    exit 1
fi

if [ ! -f "$SOUL" ]; then
    echo "error: soul document not found: $SOUL" >&2
    exit 1
fi

if [ ! -f "$CHECKER" ]; then
    echo "error: checker not found: $CHECKER" >&2
    exit 1
fi

# One parser for both sides. The installer must never re-implement hashing.
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
chmod 600 "$TMP"

if ! python3 "$CHECKER" --soul "$SOUL" --emit-baseline > "$TMP"; then
    echo "error: could not compute a baseline for $SOUL" >&2
    exit 1
fi

echo "pinning: $SOUL"
python3 - "$TMP" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
for region_id, digest in sorted(data["regions"].items()):
    print(f"  {region_id:<24} {digest[:16]}…")
PY

install -d -o root -g root -m 0755 "$DEST_DIR"

# A previous baseline is immutable; clear the flag before replacing it.
if [ -e "$DEST" ]; then
    chattr -i "$DEST" 2>/dev/null || true
fi

install -o root -g root -m 0444 "$TMP" "$DEST"

# mode 444 alone is not enough: root ignores it. +i makes even root writes take
# a visible `chattr -i` first.
if ! chattr +i "$DEST" 2>/dev/null; then
    echo "warning: could not set the immutable attribute on $DEST" >&2
    echo "         the baseline is root:root 0444, but root can still overwrite it silently" >&2
fi

echo
ls -l "$DEST"
lsattr "$DEST" 2>/dev/null || true
echo
echo "verify: python3 $CHECKER --soul $SOUL"
