#!/bin/bash
# Deploy all 4 cron jobs for the personality pipeline
# Usage: ./deploy-cron.sh [AGENT_NAME] [IDENTITY_FILE] [USER_PROFILE_FILE] [RUNTIME]
#        ./deploy-cron.sh --dry-run [same args...]
#        ./deploy-cron.sh --only "Personality Change Critic" [same args...]
#
# AGENT_WORKSPACE_DIR (env, optional) overrides MEMORY_DIR.
# MEMORY_DIR (env, default ~/.hermes) is where the pipeline actually writes.
# Identity files sit at the root on a fresh install but one level down in
# memories/ on a real deployment, so each path is resolved rather than assumed
# (root copy wins if both exist). Every job is also given MEMORY_DIR as its
# working directory, so bare filenames in the prompts resolve there instead of
# landing in whatever cwd the scheduler happened to inherit.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# AGENT_WORKSPACE_DIR takes precedence over MEMORY_DIR
if [ -n "${AGENT_WORKSPACE_DIR:-}" ]; then
    MEMORY_DIR="$AGENT_WORKSPACE_DIR"
else
    MEMORY_DIR="${MEMORY_DIR:-$HOME/.hermes}"
fi
MEMORY_DIR="$(cd "$MEMORY_DIR" 2>/dev/null && pwd -P || printf '%s' "$MEMORY_DIR")"

# Parse args
DRY_RUN=0
ONLY_JOB=""
ARGS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1; shift ;;
        --only)
            shift
            ONLY_JOB="$1"
            shift
            ;;
        *) ARGS+=("$1"); shift ;;
    esac
done
set -- "${ARGS[@]}"

# Load identity paths config (optional)
IDENTITY_PATHS_CONFIG="${IDENTITY_PATHS_CONFIG:-$REPO_ROOT/config/identity-paths.yaml}"
if [ -f "$IDENTITY_PATHS_CONFIG" ]; then
    # Use python to parse YAML since jq only handles JSON
    # We source the output to set variables in current shell
    SOUL_REL="SOUL.md"
    USER_REL="USER.md"
    MEMORY_REL="MEMORY.md"
    PROPOSALS_REL="personality-proposals.md"
    AUTONOMY_PROPOSALS_REL="autonomy-proposals.md"
    PERSONALITY_CRITIC_LOG_REL="personality-critic-log.md"
    AUTONOMY_CRITIC_LOG_REL="autonomy-critic-log.md"
    BASELINE_SOUL_REL="artifacts/soul-template.md"
    
    while IFS= read -r line; do
        case "$line" in
            SOUL_PATH=*) val="${line#*=}"; SOUL_REL="${val%\"}"; SOUL_REL="${SOUL_REL#\"}" ;;
            USER_PATH=*) val="${line#*=}"; USER_REL="${val%\"}"; USER_REL="${USER_REL#\"}" ;;
            MEMORY_PATH=*) val="${line#*=}"; MEMORY_REL="${val%\"}"; MEMORY_REL="${MEMORY_REL#\"}" ;;
            PROPOSALS_PATH=*) val="${line#*=}"; PROPOSALS_REL="${val%\"}"; PROPOSALS_REL="${PROPOSALS_REL#\"}" ;;
            AUTONOMY_PROPOSALS_PATH=*) val="${line#*=}"; AUTONOMY_PROPOSALS_REL="${val%\"}"; AUTONOMY_PROPOSALS_REL="${AUTONOMY_PROPOSALS_REL#\"}" ;;
            PERSONALITY_CRITIC_LOG=*) val="${line#*=}"; PERSONALITY_CRITIC_LOG_REL="${val%\"}"; PERSONALITY_CRITIC_LOG_REL="${PERSONALITY_CRITIC_LOG_REL#\"}" ;;
            AUTONOMY_CRITIC_LOG=*) val="${line#*=}"; AUTONOMY_CRITIC_LOG_REL="${val%\"}"; AUTONOMY_CRITIC_LOG_REL="${AUTONOMY_CRITIC_LOG_REL#\"}" ;;
            BASELINE_SOUL_PATH=*) val="${line#*=}"; BASELINE_SOUL_REL="${val%\"}"; BASELINE_SOUL_REL="${BASELINE_SOUL_REL#\"}" ;;
        esac
    done < <(python3 - "$IDENTITY_PATHS_CONFIG" << 'PY'
import yaml, sys
with open(sys.argv[1]) as f:
    data = yaml.safe_load(f) or {}
for key in ["soul_path", "user_path", "memory_path", "proposals_path", 
            "autonomy_proposals_path", "personality_critic_log", 
            "autonomy_critic_log", "baseline_soul_path"]:
    val = data.get(key)
    if val:
        print(f'{key.upper()}="{val}"')
PY
)
else
    # Defaults: files at root of memory dir
    SOUL_REL="SOUL.md"
    USER_REL="USER.md"
    MEMORY_REL="MEMORY.md"
    PROPOSALS_REL="personality-proposals.md"
    AUTONOMY_PROPOSALS_REL="autonomy-proposals.md"
    PERSONALITY_CRITIC_LOG_REL="personality-critic-log.md"
    AUTONOMY_CRITIC_LOG_REL="autonomy-critic-log.md"
    BASELINE_SOUL_REL="artifacts/soul-template.md"
fi

# Resolve to absolute paths under MEMORY_DIR
resolve_mem() {
    local rel="$1"
    printf '%s' "$MEMORY_DIR/$rel"
}

IDENTITY_FILE="${2:-$(resolve_mem "$SOUL_REL")}"
USER_PROFILE_FILE="${3:-$(resolve_mem "$USER_REL")}"
MEMORY_FILE="$(resolve_mem "$MEMORY_REL")"
PERSONALITY_PROPOSALS_FILE="$(resolve_mem "$PROPOSALS_REL")"
AUTONOMY_PROPOSALS_FILE="$(resolve_mem "$AUTONOMY_PROPOSALS_REL")"
PERSONALITY_CRITIC_LOG_FILE="$(resolve_mem "$PERSONALITY_CRITIC_LOG_REL")"
AUTONOMY_CRITIC_LOG_FILE="$(resolve_mem "$AUTONOMY_CRITIC_LOG_REL")"
BASELINE_SOUL_FILE="$REPO_ROOT/$BASELINE_SOUL_REL"

AGENT_NAME="${1:-YourAgent}"
RUNTIME="${4:-Hermes}"

MODEL="nvidia/nemotron-3-ultra-550b-a55b:free"
PROVIDER="openrouter"
CRITIC_MODEL="anthropic/claude-sonnet-4"
CRITIC_PROVIDER="anthropic"

# Read config
CRON_CONFIG="$REPO_ROOT/config/cron-schedules.yaml"
MODEL_PINNING="$REPO_ROOT/config/model-pinning.yaml"
STABILITY_LIMITS="$REPO_ROOT/config/stability-limits.yaml"

# Load model pinning config (supports critic_model/critic_provider for cross-model critic)
if [ -f "$MODEL_PINNING" ]; then
    MODEL=$(python3 -c "import yaml, json, sys; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('model', 'nvidia/nemotron-3-ultra-550b-a55b:free'))")
    PROVIDER=$(python3 -c "import yaml, json, sys; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('provider', 'openrouter'))")
    CRITIC_MODEL=$(python3 -c "import yaml, json, sys; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('critic_model', data.get('model', 'anthropic/claude-sonnet-4')))")
    CRITIC_PROVIDER=$(python3 -c "import yaml, json, sys; data = yaml.safe_load(open('$MODEL_PINNING')); print(data.get('critic_provider', data.get('provider', 'anthropic')))")
else
    MODEL="nvidia/nemotron-3-ultra-550b-a55b:free"
    PROVIDER="openrouter"
    CRITIC_MODEL="anthropic/claude-sonnet-4"
    CRITIC_PROVIDER="anthropic"
fi

# --- Auth check: verify required API keys for configured providers ----------
# Review jobs use PROVIDER, Critic jobs use CRITIC_PROVIDER
# We need the corresponding API keys to be set
check_auth() {
    local provider="$1"
    local var_name=""
    case "$provider" in
        openrouter) var_name="OPENROUTER_API_KEY" ;;
        anthropic) var_name="ANTHROPIC_API_KEY" ;;
        openai) var_name="OPENAI_API_KEY" ;;
        *) return 0 ;;  # Unknown provider, skip check
    esac
    if [ -z "${!var_name:-}" ]; then
        echo "error: missing required API key for provider '$provider': $var_name" >&2
        echo "       Set $var_name in your environment before deploying." >&2
        return 1
    fi
    return 0
}

echo "Checking API keys..."
check_auth "$PROVIDER" || exit 2
check_auth "$CRITIC_PROVIDER" || exit 2
echo "  ✓ All required API keys present"
echo ""

echo "Deploying personality pipeline for: $AGENT_NAME"
echo "Memory dir: $MEMORY_DIR"
echo "Identity file: $IDENTITY_FILE"
echo "User profile: $USER_PROFILE_FILE"
echo "Runtime: $RUNTIME"
echo ""
echo "Review model: $MODEL via $PROVIDER"
echo "Critic model: $CRITIC_MODEL via $CRITIC_PROVIDER"
echo ""

# The snapshot repo is what makes the diff cap possible: diff-cap.py needs a
# baseline commit to measure against and restore from. A dry run must not
# create directories, initialize Git metadata, or write a baseline commit.
echo ""
if [ "$DRY_RUN" -eq 1 ]; then
    echo "[DRY-RUN] Would prepare snapshot repo at: $MEMORY_DIR"
else
    echo "Preparing snapshot repo"
    "$SCRIPT_DIR/init-memory-repo.sh" "$MEMORY_DIR"
fi
echo ""

# Job definitions - name => schedule, prompt_file, deliver, extra_exprs
declare -A JOB_SCHEDULE
declare -A JOB_PROMPT_FILE
declare -A JOB_DELIVER
declare -A JOB_EXTRA_EXPRS

JOB_SCHEDULE["Personality Maturation Review"]="0 6 * * 0"
JOB_PROMPT_FILE["Personality Maturation Review"]="$REPO_ROOT/prompts/personality-review.md"
JOB_DELIVER["Personality Maturation Review"]="local"
JOB_EXTRA_EXPRS["Personality Maturation Review"]="s|{PERSONALITY_PROPOSALS_FILE}|$PERSONALITY_PROPOSALS_FILE|g"

JOB_SCHEDULE["Personality Change Critic"]="0 7 * * 0"
JOB_PROMPT_FILE["Personality Change Critic"]="$REPO_ROOT/prompts/personality-critic.md"
JOB_DELIVER["Personality Change Critic"]="origin"

JOB_SCHEDULE["Autonomy Maturation Review"]="0 21 */3 * *"
JOB_PROMPT_FILE["Autonomy Maturation Review"]="$REPO_ROOT/prompts/autonomy-review.md"
JOB_DELIVER["Autonomy Maturation Review"]="local"
JOB_EXTRA_EXPRS["Autonomy Maturation Review"]="s|{AUTONOMY_PROPOSALS_FILE}|$AUTONOMY_PROPOSALS_FILE|g"

JOB_SCHEDULE["Autonomy Change Critic"]="0 22 */3 * *"
JOB_PROMPT_FILE["Autonomy Change Critic"]="$REPO_ROOT/prompts/autonomy-critic.md"
JOB_DELIVER["Autonomy Change Critic"]="origin"

# Extra expressions for critic jobs (arrays, not strings)
JOB_EXTRA_EXPRS_PERSONALITY_CRITIC=(
    "s|{PERSONALITY_PROPOSALS_FILE}|$PERSONALITY_PROPOSALS_FILE|g"
    "s|{PERSONALITY_CRITIC_LOG_FILE}|$PERSONALITY_CRITIC_LOG_FILE|g"
    "s/{MAX_CHANGES_PER_WEEK}/2/g"
    "s/{CRITIC_BIAS}/reject/g"
    "s/{EVIDENCE_THRESHOLD}/repeated/g"
    "s|{PROTECTED_SECTIONS_LIST}|- Hard Rules\\n- Autonomy \\& Escalation|g"
    "s|{EDITABLE_SECTIONS_LIST}|- Core Personality\\n- Language Style\\n- How You Talk\\n- Grounded Warmth\\n- Critical Response Rules\\n- Tone Detection \\& Adaptation\\n- Inner State\\n- Self-Reflection|g"
)

JOB_EXTRA_EXPRS_AUTONOMY_CRITIC=(
    "s|{AUTONOMY_PROPOSALS_FILE}|$AUTONOMY_PROPOSALS_FILE|g"
    "s|{AUTONOMY_CRITIC_LOG_FILE}|$AUTONOMY_CRITIC_LOG_FILE|g"
    "s/{MAX_CHANGES_PER_WEEK}/1/g"
    "s/{CRITIC_BIAS}/reject/g"
    "s/{EVIDENCE_THRESHOLD}/repeated/g"
    "s|{PROTECTED_SECTIONS_LIST}|- Always Ask\\n- Hard Rules\\n- Critical Response Rules (safety floors)\\n- approvals.deny\\n- protected paths|g"
)

# Filter jobs if --only specified
JOB_NAMES=("Personality Maturation Review" "Personality Change Critic" "Autonomy Maturation Review" "Autonomy Change Critic")
if [ -n "$ONLY_JOB" ]; then
    FOUND=0
    for name in "${JOB_NAMES[@]}"; do
        if [ "$name" = "$ONLY_JOB" ]; then
            FOUND=1
            break
        fi
    done
    if [ "$FOUND" -eq 0 ]; then
        echo "error: unknown job '$ONLY_JOB'" >&2
        echo "Valid jobs: ${JOB_NAMES[*]}" >&2
        exit 1
    fi
    JOB_NAMES=("$ONLY_JOB")
fi

# Find existing job ID by name (read-only parse of table output)
find_job_id() {
    local name="$1"
    hermes cron list 2>/dev/null | awk -v name="$name" '
        /^[[:space:]]*[0-9a-f]{12} \[/ { id=$1 }
        $1=="Name:" && $2==name { print id; exit }
    '
}

# Build the prompt for a job
build_prompt() {
    local name="$1"
    local prompt_file="$2"
    shift 2
    local -a extra_exprs=("$@")

    local -a sed_args=(
        -e "s/{AGENT_NAME}/$AGENT_NAME/g"
        -e "s|{IDENTITY_FILE}|$IDENTITY_FILE|g"
        -e "s|{USER_PROFILE_FILE}|$USER_PROFILE_FILE|g"
        -e "s/{RUNTIME}/$RUNTIME/g"
        -e "s|{MEMORY_FILE}|$MEMORY_FILE|g"
        -e "s|{PERSONALITY_PROPOSALS_FILE}|$PERSONALITY_PROPOSALS_FILE|g"
        -e "s|{AUTONOMY_PROPOSALS_FILE}|$AUTONOMY_PROPOSALS_FILE|g"
        -e "s|{PERSONALITY_CRITIC_LOG_FILE}|$PERSONALITY_CRITIC_LOG_FILE|g"
        -e "s|{AUTONOMY_CRITIC_LOG_FILE}|$AUTONOMY_CRITIC_LOG_FILE|g"
        -e "s/{REVIEW_WINDOW}/7/g"
    )
    if [ "${#extra_exprs[@]}" -gt 0 ]; then
        for expr in "${extra_exprs[@]}"; do
            sed_args+=(-e "$expr")
        done
    fi

    local prompt
    prompt="$(sed "${sed_args[@]}" "$prompt_file")"

    if [ -z "${prompt//[[:space:]]/}" ]; then
        echo "error: prompt for '$name' came out empty from $prompt_file" >&2
        exit 4
    fi

    printf '%s' "$prompt" | jq -Rs .
}

# Get model JSON for a job
model_json_for() {
    local name="$1"
    local job_model="$MODEL"
    local job_provider="$PROVIDER"
    if [[ "$name" == *"Critic"* ]]; then
        job_model="$CRITIC_MODEL"
        job_provider="$CRITIC_PROVIDER"
    fi
    jq -c -n --arg model "$job_model" --arg provider "$job_provider" '{model: $model, provider: $provider}'
}

# Deploy or update a cron job (idempotent)
deploy_cron() {
    local name="$1"
    local schedule="$2"
    local prompt_file="$3"
    local deliver="$4"
    shift 4
    local -a extra_exprs=("$@")

    echo "Deploying: $name ($schedule)"

    local prompt_json
    prompt_json="$(build_prompt "$name" "$prompt_file" "${extra_exprs[@]}")"

    local model_json
    model_json="$(model_json_for "$name")"

    # Check if job already exists
    local existing_id
    existing_id="$(find_job_id "$name")"

    if [ -n "$existing_id" ] && [ "$existing_id" != "null" ]; then
        # Job exists - update in place (idempotent)
        echo "  → Job exists (ID: $existing_id), updating..."
        
        if [ "$DRY_RUN" -eq 1 ]; then
            echo "  [DRY-RUN] Would update job $existing_id:"
            echo "    name: $name"
            echo "    schedule: $schedule"
            echo "    deliver: $deliver"
            echo "    workdir: $MEMORY_DIR"
            echo "    model: $model_json"
        else
            hermes cron edit "$existing_id" \
                --schedule "$schedule" \
                --prompt "$prompt_json" \
                --deliver "$deliver" \
                --workdir "$MEMORY_DIR" \
                --clear-skills \
                --skill "file" --skill "delegation" --skill "terminal" --skill "session_search"
            
            if [ $? -eq 0 ]; then
                echo "  ✓ Updated: $name"
            else
                echo "  ✗ Failed to update: $name"
                return 1
            fi
        fi
    else
        # Job doesn't exist - create new
        echo "  → Creating new job..."
        
        if [ "$DRY_RUN" -eq 1 ]; then
            echo "  [DRY-RUN] Would create job:"
            echo "    name: $name"
            echo "    schedule: $schedule"
            echo "    deliver: $deliver"
            echo "    workdir: $MEMORY_DIR"
            echo "    model: $model_json"
        else
            hermes cron create \
                "$schedule" \
                "$prompt_json" \
                --name "$name" \
                --deliver "$deliver" \
                --workdir "$MEMORY_DIR" \
                --skill "file" --skill "delegation" --skill "terminal" --skill "session_search"
            
            if [ $? -eq 0 ]; then
                echo "  ✓ Created: $name"
            else
                echo "  ✗ Failed to create: $name"
                return 1
            fi
        fi
    fi
}

# Deploy each job
for name in "${JOB_NAMES[@]}"; do
    # Select the right extra expressions array
    case "$name" in
        "Personality Change Critic")
            extra=("${JOB_EXTRA_EXPRS_PERSONALITY_CRITIC[@]}")
            ;;
        "Autonomy Change Critic")
            extra=("${JOB_EXTRA_EXPRS_AUTONOMY_CRITIC[@]}")
            ;;
        *)
            extra=("${JOB_EXTRA_EXPRS[$name]}")
            ;;
    esac
    deploy_cron \
        "$name" \
        "${JOB_SCHEDULE[$name]}" \
        "${JOB_PROMPT_FILE[$name]}" \
        "${JOB_DELIVER[$name]}" \
        "${extra[@]}"
done

echo ""
echo "All ${#JOB_NAMES[@]} cron job(s) deployed!"
echo ""
echo "Next steps:"
echo "  1. Verify: ./scripts/verify-deployment.sh"
echo "  2. Review model: $MODEL via $PROVIDER"
echo "  3. Critic model: $CRITIC_MODEL via $CRITIC_PROVIDER"
echo "  4. Check logs: hermes cron list | grep -E '(Personality|Autonomy)'"
