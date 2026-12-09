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
    CONFIG_VALUES=$(python3 - "$CONFIG_FILE" << 'PY'
import json
import re
import sys
import yaml

with open(sys.argv[1], encoding="utf-8") as f:
    data = yaml.safe_load(f) or {}
if not isinstance(data, dict):
    raise SystemExit("health-check config must be a mapping")

thresholds = data.get("thresholds", {})
required = data.get("required_keys", {})
if not isinstance(thresholds, dict) or not isinstance(required, dict):
    raise SystemExit("thresholds and required_keys must be mappings")

threshold_names = (
    "personality_review_days",
    "personality_critic_days",
    "autonomy_review_days",
    "autonomy_critic_days",
)
validated_thresholds = {}
for name, default in zip(threshold_names, (8, 8, 4, 4)):
    value = thresholds.get(name, default)
    if type(value) is not int or not 0 <= value <= 36500:
        raise SystemExit(f"{name} must be an integer from 0 to 36500")
    validated_thresholds[name] = value

validated_keys = {}
for provider, default in (("openrouter", "OPENROUTER_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY")):
    value = required.get(provider, default)
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise SystemExit(f"required_keys.{provider} must be an environment variable name")
    validated_keys[provider] = value

print(json.dumps({"thresholds": validated_thresholds, "required_keys": validated_keys}))
PY
    ) || { echo "error: invalid health-check config: $CONFIG_FILE" >&2; exit 2; }
    PERSONALITY_REVIEW_DAYS=$(jq -er '.thresholds.personality_review_days' <<< "$CONFIG_VALUES")
    PERSONALITY_CRITIC_DAYS=$(jq -er '.thresholds.personality_critic_days' <<< "$CONFIG_VALUES")
    AUTONOMY_REVIEW_DAYS=$(jq -er '.thresholds.autonomy_review_days' <<< "$CONFIG_VALUES")
    AUTONOMY_CRITIC_DAYS=$(jq -er '.thresholds.autonomy_critic_days' <<< "$CONFIG_VALUES")
    REQUIRED_KEYS_OPENROUTER=$(jq -er '.required_keys.openrouter' <<< "$CONFIG_VALUES")
    REQUIRED_KEYS_ANTHROPIC=$(jq -er '.required_keys.anthropic' <<< "$CONFIG_VALUES")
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
if ! jq -e 'type == "array" or type == "object"' <<< "$JOBS_JSON" >/dev/null; then
    echo "ERROR: cron list returned invalid JSON" >&2
    exit 1
fi
mapfile -t jobs < <(jq -c '[.. | objects | select(.name? | strings | test("Personality|Autonomy"))][]' <<< "$JOBS_JSON")

EXPECTED_JOBS=(
    "Personality Maturation Review"
    "Personality Change Critic"
    "Autonomy Maturation Review"
    "Autonomy Change Critic"
)
for expected in "${EXPECTED_JOBS[@]}"; do
    if ! jq -e --arg name "$expected" '[.. | objects | select(.name? == $name)] | length > 0' <<< "$JOBS_JSON" >/dev/null; then
        echo "  âœ— MISSING JOB: $expected"
        UNHEALTHY=1
    fi
done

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
