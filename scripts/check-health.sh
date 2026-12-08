#!/usr/bin/env bash
# Health check for personality pipeline cron jobs
# Usage: ./check-health.sh [--config CONFIG_FILE]
#        ./check-health.sh --help
#
# Exit codes: 0 = healthy, 1 = warnings (stale/error), 2 = bad input
#
# Environment:
#   AGENT_WORKSPACE_DIR (optional) - not used directly, but hermes cron list
#   may read cron jobs from the workspace if configured.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

CONFIG_FILE="${REPO_ROOT}/config/health-check.yaml"

usage() {
    cat <<'EOF'
Health check for personality pipeline cron jobs

Usage: check-health.sh [--config CONFIG_FILE]

Checks:
  - Review/critic jobs haven't exceeded max days since last run
  - Jobs aren't failing due to model/provider errors
  - Required API keys are present for configured providers

Exit codes: 0 = healthy, 1 = warnings, 2 = bad input
EOF
}

# Parse args
while [ $# -gt 0 ]; do
    case "$1" in
        --config)
            shift
            CONFIG_FILE="$1"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "error: unknown option: $1" >&2
            usage
            exit 2
            ;;
    esac
done

# Load config (YAML via python)
PERSONALITY_REVIEW_DAYS=8
PERSONALITY_CRITIC_DAYS=8
AUTONOMY_REVIEW_DAYS=4
AUTONOMY_CRITIC_DAYS=4
REQUIRED_KEYS_OPENROUTER="OPENROUTER_API_KEY"
REQUIRED_KEYS_ANTHROPIC="ANTHROPIC_API_KEY"

if [ -f "$CONFIG_FILE" ]; then
    eval "$(python3 - "$CONFIG_FILE" << 'PY'
import yaml, sys, os
with open(sys.argv[1]) as f:
    data = yaml.safe_load(f) or {}

thresholds = data.get("thresholds", {})
print(f'PERSONALITY_REVIEW_DAYS={thresholds.get("personality_review_days", 8)}')
print(f'PERSONALITY_CRITIC_DAYS={thresholds.get("personality_critic_days", 8)}')
print(f'AUTONOMY_REVIEW_DAYS={thresholds.get("autonomy_review_days", 4)}')
print(f'AUTONOMY_CRITIC_DAYS={thresholds.get("autonomy_critic_days", 4)}')

required = data.get("required_keys", {})
print(f'REQUIRED_KEYS_OPENROUTER={required.get("openrouter", "OPENROUTER_API_KEY")}')
print(f'REQUIRED_KEYS_ANTHROPIC={required.get("anthropic", "ANTHROPIC_API_KEY")}')
PY
)"
else
    echo "note: config not found at $CONFIG_FILE, using defaults"
fi

# Helper: get days since timestamp
days_since() {
    local ts="$1"
    # Convert to epoch seconds
    local epoch
    epoch=$(date -d "$ts" +%s 2>/dev/null) || epoch=$(date -j -f "%Y-%m-%dT%H:%M:%S%z" "$ts" +%s 2>/dev/null) || return 1
    local now
    now=$(date +%s)
    echo $(( (now - epoch) / 86400 ))
}

# Get cron jobs as JSON
JOBS_JSON=$(hermes cron list --json 2>/dev/null)
if [ -z "$JOBS_JSON" ] || [ "$JOBS_JSON" = "[]" ]; then
    echo "ERROR: no personality pipeline jobs found"
    exit 1
fi

UNHEALTHY=0

echo "=== Personality Pipeline Health Check ==="
echo "Config: $CONFIG_FILE"
echo ""

# Check API keys first
echo "--- API Key Check ---"
if [ -z "${!REQUIRED_KEYS_OPENROUTER:-}" ]; then
    echo "  ✗ MISSING API KEY: $REQUIRED_KEYS_OPENROUTER (required for OpenRouter models)"
    UNHEALTHY=1
else
    echo "  ✓ $REQUIRED_KEYS_OPENROUTER present"
fi

if [ -z "${!REQUIRED_KEYS_ANTHROPIC:-}" ]; then
    echo "  ✗ MISSING API KEY: $REQUIRED_KEYS_ANTHROPIC (required for Anthropic models)"
    UNHEALTHY=1
else
    echo "  ✓ $REQUIRED_KEYS_ANTHROPIC present"
fi
echo ""

# Check each job
echo "--- Job Status Check ---"
# Read all jobs into an array first to avoid subshell issue with pipe
mapfile -t jobs < <(echo "$JOBS_JSON" | jq -c '.[] | select(.name | test("Personality|Autonomy"))')

for job in "${jobs[@]}"; do
    name=$(echo "$job" | jq -r '.name')
    last_run=$(echo "$job" | jq -r '.last_run // ""')
    status=$(echo "$job" | jq -r '.status // "unknown"')
    model=$(echo "$job" | jq -r '.model.model // "unknown"')
    provider=$(echo "$job" | jq -r '.model.provider // "unknown"')

    # Determine threshold based on job name
    threshold=0
    case "$name" in
        "Personality Maturation Review") threshold=$PERSONALITY_REVIEW_DAYS ;;
        "Personality Change Critic") threshold=$PERSONALITY_CRITIC_DAYS ;;
        "Autonomy Maturation Review") threshold=$AUTONOMY_REVIEW_DAYS ;;
        "Autonomy Change Critic") threshold=$AUTONOMY_CRITIC_DAYS ;;
        *) threshold=8 ;;
    esac

    # Check model error status
    if [ "$status" = "error" ]; then
        last_error=$(echo "$job" | jq -r '.last_error // "unknown error"')
        echo "  ✗ MODEL ERROR: $name ($model via $provider)"
        echo "      Last error: $last_error"
        UNHEALTHY=1
        continue
    fi

    # Check staleness
    if [ -n "$last_run" ] && [ "$last_run" != "null" ] && [ "$last_run" != "" ]; then
        days=$(days_since "$last_run")
        if [ $? -eq 0 ]; then
            if [ "$days" -gt "$threshold" ]; then
                echo "  ✗ STALE: $name — last run $days days ago (threshold: $threshold days)"
                UNHEALTHY=1
            else
                echo "  ✓ OK: $name — last run $days days ago (threshold: $threshold days)"
            fi
        else
            echo "  ? UNKNOWN: $name — cannot parse last_run: $last_run"
        fi
    else
        echo "  ? NEVER RUN: $name — no last_run recorded"
    fi
done

echo ""
if [ "$UNHEALTHY" -eq 0 ]; then
    echo "=== ALL CHECKS PASSED ==="
    exit 0
else
    echo "=== HEALTH CHECK FAILED ==="
    exit 1
fi