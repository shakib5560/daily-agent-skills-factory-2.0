#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/mnt/data/Projects/daily-agent-skills-factory-2.0"
LOG_FILE="$REPO_DIR/logs/factory.log"
LOCK_FILE="$REPO_DIR/.last_run_date"
MODEL="gemini-4-hydrogen-high" # Match your `agy models` slug
TODAY=$(date +%Y-%m-%d)

export PATH="$HOME/.local/bin:$HOME/.antigravity/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

cd "$REPO_DIR"

# Skip if already completed today
if [[ -f "$LOCK_FILE" ]] && [[ "$(cat "$LOCK_FILE")" == "$TODAY" ]]; then
    log "Skills already generated for $TODAY. Skipping."
    exit 0
fi

# Wait for network on boot
for i in {1..30}; do
    if ping -c 1 -W 2 github.com &>/dev/null; then
        break
    fi
    sleep 5
done

log "Starting daily skill generation for $TODAY using $MODEL + Anthropic skill-creator..."
git pull --rebase origin main >> "$LOG_FILE" 2>&1 || true

PROMPT="Read and strictly follow the skill creation workflow and standards in '.agent/skills/skill-creator/SKILL.md'.
Your task for $TODAY:
1. Check the 'skills/' directory (create it if it doesn't exist) so you do not duplicate any existing skill.
2. Using the Anthropic skill-creator guidelines, create exactly 5 new, practical, production-grade agent skills under 'skills/<skill-name>/SKILL.md' (and any supporting scripts/references inside each skill folder if helpful).
3. Ensure every SKILL.md starts with valid YAML frontmatter containing 'name' (lowercase hyphenated) and a single-line 'description'.
4. Do NOT edit README.md and do NOT run git commands."

if agy -p "$PROMPT" --model "$MODEL" >> "$LOG_FILE" 2>&1; then
    log "Antigravity CLI finished generating 5 skills."
else
    log "ERROR: Antigravity CLI failed."
    exit 1
fi

# Deterministically rebuild README.md
python3 "$REPO_DIR/scripts/update_readme.py" >> "$LOG_FILE" 2>&1

# Commit and push
if [[ -n "$(git status --porcelain)" ]]; then
    git add -A
    git commit -m "feat(skills): generate 5 daily skills for $TODAY & update README" >> "$LOG_FILE" 2>&1
    git push origin main >> "$LOG_FILE" 2>&1
    echo "$TODAY" > "$LOCK_FILE"
    log "Pushed 5 new skills and updated README.md for $TODAY."
else
    log "No changes detected."
fi
