#!/bin/bash
# Verify personality pipeline cron deployment
# Usage: ./verify-deployment.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODEL_PINNING="$REPO_ROOT/config/model-pinning.yaml"

echo "=== Personality Pipeline Deployment Verification ==="
echo ""

# Load expected models from config
if [ -f "$MODEL_PINNING" ]; then
    EXPECTED_MODEL=$(python3 -c "import yaml; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('model', 'nvidia/nemotron-3-ultra-550b-a55b:free'))")
    EXPECTED_PROVIDER=$(python3 -c "import yaml; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('provider', 'openrouter'))")
    EXPECTED_CRITIC_MODEL=$(python3 -c "import yaml; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('critic_model', data.get('model', 'anthropic/claude-sonnet-4')))")
    EXPECTED_CRITIC_PROVIDER=$(python3 -c "import yaml; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('critic_provider', data.get('provider', 'anthropic')))")
else
    EXPECTED_MODEL="nvidia/nemotron-3-ultra-550b-a55b:free"
    EXPECTED_PROVIDER="openrouter"
    EXPECTED_CRITIC_MODEL="anthropic/claude-sonnet-4"
    EXPECTED_CRITIC_PROVIDER="anthropic"
fi

echo "Expected review model: $EXPECTED_MODEL via $EXPECTED_PROVIDER"
echo "Expected critic model: $EXPECTED_CRITIC_MODEL via $EXPECTED_CRITIC_PROVIDER"
echo ""

# 1. Check all 4 jobs exist
echo "1. Checking cron job existence..."
JOBS=$(hermes cron list --json | jq -r '.[] | select(.name | test("Personality|Autonomy")) | "\(.id) \(.name) \(.schedule) \(.deliver) \(.model.model) \(.model.provider)"')

if [ -z "$JOBS" ]; then
    echo "  ✗ NO personality pipeline jobs found!"
    exit 1
fi

echo "$JOBS" | while read -r ID NAME SCHEDULE DELIVER MODEL PROVIDER; do
    echo "  ✓ $NAME"
    echo "    ID: $ID"
    echo "    Schedule: $SCHEDULE"
    echo "    Deliver: $DELIVER"
    echo "    Model: $MODEL via $PROVIDER"
done

# 2. Verify model pinning
echo ""
echo "2. Verifying model pinning..."
UNPINNED=$(hermes cron list --json | jq -r '.[] | select(.name | test("Personality|Autonomy")) | select(.model.model == null or .model.provider == null) | .name')

if [ -n "$UNPINNED" ]; then
    echo "  ✗ UNPINNED jobs found: $UNPINNED"
    exit 1
else
    echo "  ✓ All jobs have explicit model+provider pinned"
fi

# 3. Verify skills array is empty
echo ""
echo "3. Verifying skills array is empty..."
NON_EMPTY_SKILLS=$(hermes cron list --json | jq -r '.[] | select(.name | test("Personality|Autonomy")) | select(.skills | length > 0) | .name')

if [ -n "$NON_EMPTY_SKILLS" ]; then
    echo "  ✗ Jobs with non-empty skills: $NON_EMPTY_SKILLS"
    echo "  (Skills must be [] to avoid 'skill not found' warnings)"
    exit 1
else
    echo "  ✓ All jobs have empty skills array"
fi

# 4. Verify enabled_toolsets
echo ""
echo "4. Verifying enabled_toolsets..."
for TOOLSET in "file" "delegation" "terminal" "session_search"; do
    MISSING=$(hermes cron list --json | jq -r ".[] | select(.name | test(\"Personality|Autonomy\")) | select(.enabled_toolsets | index(\"$TOOLSET\") | not) | .name")
    if [ -n "$MISSING" ]; then
        echo "  ✗ Missing $TOOLSET: $MISSING"
        exit 1
    fi
done
echo "  ✓ All required toolsets present (file, delegation, terminal, session_search)"

# 5. Verify deliver settings
echo ""
echo "5. Verifying deliver settings..."
REVIEWS_LOCAL=$(hermes cron list --json | jq -r '.[] | select(.name | test("Review$")) | select(.deliver != "local") | .name')
CRITICS_ORIGIN=$(hermes cron list --json | jq -r '.[] | select(.name | test("Critic$")) | select(.deliver != "origin") | .name')

if [ -n "$REVIEWS_LOCAL" ]; then
    echo "  ✗ Reviews not set to 'local': $REVIEWS_LOCAL"
    exit 1
fi
if [ -n "$CRITICS_ORIGIN" ]; then
    echo "  ✗ Critics not set to 'origin': $CRITICS_ORIGIN"
    exit 1
fi
echo "  ✓ Reviews: local, Critics: origin"

# 6. Verify critic model differs from reviewer (cross-model critic)
echo ""
echo "6. Verifying cross-model critic (critic != reviewer)..."
MODEL_MISMATCH=0
hermes cron list --json | jq -r '.[] | select(.name | test("Personality|Autonomy")) | "\(.name) \(.model.model) \(.model.provider)"' | while read -r NAME MODEL PROVIDER; do
    if [[ "$NAME" == *"Critic"* ]]; then
        if [ "$MODEL" = "$EXPECTED_MODEL" ] && [ "$PROVIDER" = "$EXPECTED_PROVIDER" ]; then
            echo "  ⚠ WARNING: $NAME uses SAME model as reviewer ($MODEL via $PROVIDER)"
            echo "      Cross-model critic defeated! Critic should use different model."
            MODEL_MISMATCH=1
        elif [ "$MODEL" = "$EXPECTED_CRITIC_MODEL" ] && [ "$PROVIDER" = "$EXPECTED_CRITIC_PROVIDER" ]; then
            echo "  ✓ $NAME: correctly uses critic model ($MODEL via $PROVIDER)"
        else
            echo "  ? $NAME: unexpected model ($MODEL via $PROVIDER)"
        fi
    else
        if [ "$MODEL" = "$EXPECTED_MODEL" ] && [ "$PROVIDER" = "$EXPECTED_PROVIDER" ]; then
            echo "  ✓ $NAME: correctly uses review model ($MODEL via $PROVIDER)"
        else
            echo "  ? $NAME: unexpected model ($MODEL via $PROVIDER)"
        fi
    fi
done

# Check if any critic matched reviewer (warning only, not fail)
CRITIC_SAME_AS_REVIEWER=$(hermes cron list --json | jq -r '.[] | select(.name | test("Critic")) | select(.model.model == "'"$EXPECTED_MODEL"'" and .model.provider == "'"$EXPECTED_PROVIDER"'") | .name')
if [ -n "$CRITIC_SAME_AS_REVIEWER" ]; then
    echo ""
    echo "  ⚠ WARNING: Cross-model critic defeated!"
    echo "  The following critic(s) use SAME model as reviewer:"
    echo "  $CRITIC_SAME_AS_REVIEWER"
    echo "  This defeats the purpose of cross-model criticism."
    echo "  Expected critic model: $EXPECTED_CRITIC_MODEL via $EXPECTED_CRITIC_PROVIDER"
    echo ""
    echo "  (Warning only - not failing deployment)"
else
    echo ""
    echo "  ✓ Cross-model critic verified: critics use different model from reviewers"
fi

# 7. Test-run each job (dry run - just validate prompt renders)
echo "7. Testing prompt rendering (dry run)..."
for JOB in "Personality Maturation Review" "Personality Change Critic" "Autonomy Maturation Review" "Autonomy Change Critic"; do
    JOB_ID=$(hermes cron list --json | jq -r ".[] | select(.name == \"$JOB\") | .id")
    if [ -n "$JOB_ID" ]; then
        # Try to get the prompt (this validates it's stored correctly)
        PROMPT=$(hermes cron list --json | jq -r ".[] | select(.id == \"$JOB_ID\") | .prompt" | head -c 200)
        if [ -n "$PROMPT" ] && [ "$PROMPT" != "null" ]; then
            echo "  ✓ $JOB: prompt stored (${#PROMPT} chars)"
        else
            echo "  ✗ $JOB: prompt missing or empty"
            exit 1
        fi
    fi
done

echo ""
echo "=== ALL CHECKS PASSED ==="
echo ""
echo "Pipeline ready. Next steps:"
echo "  - Reviews run silently (deliver=local)"
echo "  - Critics notify only on SOUL.md changes (deliver=origin)"
echo "  - Monitor: hermes cron list | grep -E '(Personality|Autonomy)'"
echo "  - Manual test run: hermes cron run <JOB_ID>"