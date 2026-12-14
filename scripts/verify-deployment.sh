#!/bin/bash
# Verify personality pipeline cron deployment
# Usage: ./verify-deployment.sh
# Exits 0 if all checks pass, 1 if any mismatch (model/provider), 2 if bad input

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

echo "=== Personality Pipeline Deployment Verification ==="
echo ""
echo "Expected review model: $EXPECTED_MODEL via $EXPECTED_PROVIDER"
echo "Expected critic model: $EXPECTED_CRITIC_MODEL via $EXPECTED_CRITIC_PROVIDER"
echo ""

# Read live jobs from JSON file (NOT from hermes cron list --json which doesn't exist)
JOBS_FILE="${HERMES_JOBS_FILE:-$HOME/.hermes/cron/jobs.json}"
if [ ! -f "$JOBS_FILE" ]; then
    echo "error: jobs file not found at $JOBS_FILE" >&2
    exit 2
fi

# Use python to do the verification properly (handles spaces in names, exact string compare)
python3 - "$JOBS_FILE" "$EXPECTED_MODEL" "$EXPECTED_PROVIDER" "$EXPECTED_CRITIC_MODEL" "$EXPECTED_CRITIC_PROVIDER" << 'PY'
import json, sys

jobs_file = sys.argv[1]
expected_model = sys.argv[2]
expected_provider = sys.argv[3]
expected_critic_model = sys.argv[4]
expected_critic_provider = sys.argv[5]

with open(jobs_file) as f:
    data = json.load(f)

jobs = data.get("jobs", [])
target_names = [
    "Personality Maturation Review",
    "Personality Change Critic",
    "Autonomy Maturation Review",
    "Autonomy Change Critic"
]

found = {name: False for name in target_names}
all_ok = True

for job in jobs:
    name = job.get("name", "")
    if name not in target_names:
        continue
    
    found[name] = True
    job_id = job.get("id", "?")
    model = job.get("model", {}).get("model") if isinstance(job.get("model"), dict) else job.get("model")
    provider = job.get("model", {}).get("provider") if isinstance(job.get("model"), dict) else job.get("provider")
    
    print(f"  ✓ {name}")
    print(f"    ID: {job_id}")
    print(f"    Model: {model} via {provider}")
    
    # Determine expected model based on job name
    if "Critic" in name:
        exp_model = expected_critic_model
        exp_provider = expected_critic_provider
    else:
        exp_model = expected_model
        exp_provider = expected_provider
    
    # Exact string comparison (including :free suffix)
    if model != exp_model:
        print(f"    ✗ MODEL MISMATCH: expected '{exp_model}', got '{model}'")
        all_ok = False
    if provider != exp_provider:
        print(f"    ✗ PROVIDER MISMATCH: expected '{exp_provider}', got '{provider}'")
        all_ok = False
    
    if model == exp_model and provider == exp_provider:
        print(f"    ✓ Model matches config")

# Check all 4 jobs exist
missing = [name for name, ok in found.items() if not ok]
if missing:
    print(f"  ✗ MISSING jobs: {', '.join(missing)}")
    all_ok = False

# Check unpinned jobs (model or provider is null/empty)
for job in jobs:
    name = job.get("name", "")
    if name not in target_names:
        continue
    model = job.get("model", {}).get("model") if isinstance(job.get("model"), dict) else job.get("model")
    provider = job.get("model", {}).get("provider") if isinstance(job.get("model"), dict) else job.get("provider")
    if not model or not provider:
        print(f"  ✗ UNPINNED job: {name} (model={model}, provider={provider})")
        all_ok = False

# Check skills array is empty
for job in jobs:
    name = job.get("name", "")
    if name not in target_names:
        continue
    skills = job.get("skills", [])
    if skills and len(skills) > 0:
        print(f"  ✗ Non-empty skills: {name} ({skills})")
        print(f"    (Skills must be [] to avoid 'skill not found' warnings)")
        all_ok = False

# Check enabled_toolsets
required_toolsets = ["file", "delegation", "terminal", "session_search"]
for job in jobs:
    name = job.get("name", "")
    if name not in target_names:
        continue
    enabled = job.get("enabled_toolsets", [])
    if enabled is None:
        enabled = []
    for ts in required_toolsets:
        if ts not in enabled:
            print(f"  ✗ Missing toolset '{ts}': {name}")
            all_ok = False

# Check deliver settings
for job in jobs:
    name = job.get("name", "")
    if name not in target_names:
        continue
    deliver = job.get("deliver", "")
    if name.endswith("Review") and deliver != "local":
        print(f"  ✗ Review not 'local': {name} (deliver={deliver})")
        all_ok = False
    elif name.endswith("Critic") and deliver != "origin":
        print(f"  ✗ Critic not 'origin': {name} (deliver={deliver})")
        all_ok = False

if all_ok:
    print("")
    print("=== ALL CHECKS PASSED ===")
    sys.exit(0)
else:
    print("")
    print("=== VERIFICATION FAILED ===")
    sys.exit(1)
PY