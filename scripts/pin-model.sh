#!/bin/bash
# Pin model + provider on the 4 personality pipeline cron jobs
# Usage: ./pin-model.sh [review_model] [review_provider] [critic_model] [critic_provider]
#   Without args: reads from config/model-pinning.yaml (or .example) and pins accordingly

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="${CONFIG_DIR:-$REPO_ROOT/config}"

# Load expected models from config (single source of truth)
MODEL_PINNING="$CONFIG_DIR/model-pinning.yaml"
if [ ! -f "$MODEL_PINNING" ]; then
    MODEL_PINNING="$CONFIG_DIR/model-pinning.yaml.example"
fi

if [ -f "$MODEL_PINNING" ]; then
    EXPECTED_MODEL=$(python3 -c "import yaml; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('model', 'nvidia/nemotron-3-ultra-550b-a55b:free'))")
    EXPECTED_PROVIDER=$(python3 -c "import yaml; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('provider', 'openrouter'))")
    EXPECTED_CRITIC_MODEL=$(python3 -c "import yaml; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('critic_model', 'anthropic/claude-sonnet-4'))")
    EXPECTED_CRITIC_PROVIDER=$(python3 -c "import yaml; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('critic_provider', 'anthropic'))")
else
    echo "error: model-pinning.yaml not found in $CONFIG_DIR" >&2
    exit 2
fi

# Allow CLI override
REVIEW_MODEL="${1:-$EXPECTED_MODEL}"
REVIEW_PROVIDER="${2:-$EXPECTED_PROVIDER}"
CRITIC_MODEL="${3:-$EXPECTED_CRITIC_MODEL}"
CRITIC_PROVIDER="${4:-$EXPECTED_CRITIC_PROVIDER}"

echo "Pinning review model: $REVIEW_MODEL via $REVIEW_PROVIDER"
echo "Pinning critic model: $CRITIC_MODEL via $CRITIC_PROVIDER"
echo ""

# Read live jobs from JSON file (NOT from hermes cron list --json which doesn't exist)
JOBS_FILE="${HERMES_JOBS_FILE:-$HOME/.hermes/cron/jobs.json}"
if [ ! -f "$JOBS_FILE" ]; then
    echo "error: jobs file not found at $JOBS_FILE" >&2
    exit 1
fi

# Find the 4 personality pipeline jobs and pin them
# Use python to parse JSON properly (job names contain spaces)
python3 - "$JOBS_FILE" "$REVIEW_MODEL" "$REVIEW_PROVIDER" "$CRITIC_MODEL" "$CRITIC_PROVIDER" << 'PY'
import json, sys, subprocess, os

jobs_file = sys.argv[1]
review_model = sys.argv[2]
review_provider = sys.argv[3]
critic_model = sys.argv[4]
critic_provider = sys.argv[5]

with open(jobs_file) as f:
    data = json.load(f)

jobs = data.get("jobs", [])
target_names = [
    "Personality Maturation Review",
    "Personality Change Critic",
    "Autonomy Maturation Review",
    "Autonomy Change Critic"
]

for job in jobs:
    name = job.get("name", "")
    if name not in target_names:
        continue
    
    job_id = job.get("id")
    if not job_id:
        print(f"  ✗ {name}: no id found", file=sys.stderr)
        continue
    
    # Determine which model to pin based on job name
    if "Critic" in name:
        model = critic_model
        provider = critic_provider
    else:
        model = review_model
        provider = review_provider
    
    # Update the job via cronjob action=update
    model_json = f'{{"model": "{model}", "provider": "{provider}"}}'
    result = subprocess.run(
        ["cronjob", "action=update", f"job_id={job_id}", f"model={model_json}"],
        capture_output=True, text=True
    )
    
    if result.returncode == 0:
        print(f"  ✓ {name} ({job_id}) pinned to {model} via {provider}")
    else:
        print(f"  ✗ {name} ({job_id}): {result.stderr.strip()}", file=sys.stderr)

print("")
print("Verification: run ./scripts/verify-deployment.sh")
PY