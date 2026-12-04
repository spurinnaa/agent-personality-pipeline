#!/bin/bash
# Deploy all 4 cron jobs for the personality pipeline
# Usage: ./deploy-cron.sh [AGENT_NAME] [IDENTITY_FILE] [USER_PROFILE_FILE] [RUNTIME]
#
# MEMORY_DIR (env, default ~/.hermes) is where the pipeline actually writes.
# Identity files sit at the root on a fresh install but one level down in
# memories/ on a real deployment, so each path is resolved rather than assumed
# (root copy wins if both exist). Every job is also given MEMORY_DIR as its
# working directory, so bare filenames in the prompts resolve there instead of
# landing in whatever cwd the scheduler happened to inherit.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

MEMORY_DIR="${MEMORY_DIR:-$HOME/.hermes}"
MEMORY_DIR="$(cd "$MEMORY_DIR" 2>/dev/null && pwd -P || printf '%s' "$MEMORY_DIR")"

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
    MODEL=$(jq -r '.model // "nvidia/nemotron-3-ultra-550b-a55b:free"' "$MODEL_PINNING")
    PROVIDER=$(jq -r '.provider // "openrouter"' "$MODEL_PINNING")
    CRITIC_MODEL=$(jq -r '.critic_model // .model // "anthropic/claude-sonnet-4"' "$MODEL_PINNING")
    CRITIC_PROVIDER=$(jq -r '.critic_provider // .provider // "anthropic"' "$MODEL_PINNING")
else
    MODEL="nvidia/nemotron-3-ultra-550b-a55b:free"
    PROVIDER="openrouter"
    CRITIC_MODEL="anthropic/claude-sonnet-4"
    CRITIC_PROVIDER="anthropic"
fi

echo "Deploying personality pipeline for: $AGENT_NAME"
echo "Memory dir: $MEMORY_DIR"
echo "Identity file: $IDENTITY_FILE"
echo "User profile: $USER_PROFILE_FILE"
echo "Runtime: $RUNTIME"
echo ""
echo "Review model: $MODEL via $PROVIDER"
echo "Critic model: $CRITIC_MODEL via $CRITIC_PROVIDER"

# The snapshot repo is what makes the diff cap possible: diff-cap.py needs a
# baseline commit to measure against and restore from.
echo ""
echo "Preparing snapshot repo"
"$SCRIPT_DIR/init-memory-repo.sh" "$MEMORY_DIR"
echo ""

# Function to deploy a cron job
deploy_cron() {
    local name="$1"
    local schedule="$2"
    local prompt_file="$3"
    local deliver="$4"
    shift 4
    local -a extra_exprs=("$@")

    echo "Deploying: $name ($schedule)"

    # Build the sed program as an argv array. The previous version passed the
    # extra expressions as one pre-quoted string and word-split it, so sed
    # received a literal leading quote and died with "unknown command". The
    # error was swallowed by `local prompt=$(...)`, which masked the exit
    # status, so every job was deployed with an empty prompt.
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

    # Two statements, not `local prompt=$(...)`: the assignment form masks the
    # exit status and would hide a failed substitution again.
    local prompt
    prompt="$(sed "${sed_args[@]}" "$prompt_file")"

    if [ -z "${prompt//[[:space:]]/}" ]; then
        echo "error: prompt for '$name' came out empty from $prompt_file" >&2
        exit 4
    fi

    # Escape for JSON
    local prompt_json
    prompt_json="$(printf '%s' "$prompt" | jq -Rs .)"
    local model_json
    # Use critic model if this is a critic job (name contains "Critic")
    local job_model="$MODEL"
    local job_provider="$PROVIDER"
    if [[ "$name" == *"Critic"* ]]; then
        job_model="$CRITIC_MODEL"
        job_provider="$CRITIC_PROVIDER"
    fi
    model_json="$(jq -c -n --arg model "$job_model" --arg provider "$job_provider" '{model: $model, provider: $provider}')"

    # Create cron job
    cronjob action=create \
        schedule="$schedule" \
        prompt="$prompt_json" \
        name="$name" \
        skills='[]' \
        enabled_toolsets='["file","delegation","terminal","session_search"]' \
        deliver="$deliver" \
        workdir="$MEMORY_DIR" \
        model="$model_json"
    
    if [ $? -eq 0 ]; then
        echo "  ✓ Deployed: $name"
    else
        echo "  ✗ Failed: $name"
        return 1
    fi
}

# Deploy Personality Review (Weekly Sun 06:00)
deploy_cron \
    "Personality Maturation Review" \
    "0 6 * * 0" \
    "$REPO_ROOT/prompts/personality-review.md" \
    "local" \
    "s|{PERSONALITY_PROPOSALS_FILE}|$PERSONALITY_PROPOSALS_FILE|g"

# Deploy Personality Critic (Weekly Sun 07:00)
deploy_cron \
    "Personality Change Critic" \
    "0 7 * * 0" \
    "$REPO_ROOT/prompts/personality-critic.md" \
    "origin" \
    "s|{PERSONALITY_PROPOSALS_FILE}|$PERSONALITY_PROPOSALS_FILE|g" \
    "s|{PERSONALITY_CRITIC_LOG_FILE}|$PERSONALITY_CRITIC_LOG_FILE|g" \
    's/{MAX_CHANGES_PER_WEEK}/2/g' \
    's/{CRITIC_BIAS}/reject/g' \
    's/{EVIDENCE_THRESHOLD}/repeated/g' \
    's|{PROTECTED_SECTIONS_LIST}|- Hard Rules\n- Autonomy \& Escalation|g' \
    's|{EDITABLE_SECTIONS_LIST}|- Core Personality\n- Language Style\n- How You Talk\n- Grounded Warmth\n- Critical Response Rules\n- Tone Detection \& Adaptation\n- Inner State\n- Self-Reflection|g'

# Deploy Autonomy Review (Every 3 days 21:00)
deploy_cron \
    "Autonomy Maturation Review" \
    "0 21 */3 * *" \
    "$REPO_ROOT/prompts/autonomy-review.md" \
    "local" \
    "s|{AUTONOMY_PROPOSALS_FILE}|$AUTONOMY_PROPOSALS_FILE|g"

# Deploy Autonomy Critic (Every 3 days 22:00)
deploy_cron \
    "Autonomy Change Critic" \
    "0 22 */3 * *" \
    "$REPO_ROOT/prompts/autonomy-critic.md" \
    "origin" \
    "s|{AUTONOMY_PROPOSALS_FILE}|$AUTONOMY_PROPOSALS_FILE|g" \
    "s|{AUTONOMY_CRITIC_LOG_FILE}|$AUTONOMY_CRITIC_LOG_FILE|g" \
    's/{MAX_CHANGES_PER_WEEK}/1/g' \
    's/{CRITIC_BIAS}/reject/g' \
    's/{EVIDENCE_THRESHOLD}/repeated/g' \
    's|{PROTECTED_SECTIONS_LIST}|- Always Ask\n- Hard Rules\n- Critical Response Rules (safety floors)\n- approvals.deny\n- protected paths|g'

echo ""
echo "All 4 cron jobs deployed!"
echo ""
echo "Next steps:"
echo "  1. Verify: ./scripts/verify-deployment.sh"
echo "  2. Review model: $MODEL via $PROVIDER"
echo "  3. Critic model: $CRITIC_MODEL via $CRITIC_PROVIDER"
echo "  4. Check logs: hermes cron list | grep -E '(Personality|Autonomy)'"