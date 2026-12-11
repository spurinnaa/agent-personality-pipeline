#!/bin/sh
# Install the pre-commit secret/identity scan into this clone.
set -eu
ROOT=$(git rev-parse --show-toplevel)
HOOK="$ROOT/.git/hooks/pre-commit"
cat > "$HOOK" <<'EOF'
#!/bin/sh
exec python3 "$(git rev-parse --show-toplevel)/scripts/precommit_scan.py" --staged
EOF
chmod +x "$HOOK"
echo "installed: $HOOK"
