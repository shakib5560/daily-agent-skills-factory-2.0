#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/mnt/data/Projects/daily-agent-skills-factory-2.0"
LOG_FILE="$REPO_DIR/logs/factory.log"
LOCK_FILE="$REPO_DIR/.last_run_date"
MODEL="gemini-4-hydrogen-high" # Update if `agy models` shows a different slug
TODAY=$(date +%Y-%m-%d)

# Ensure PATH includes agy and standard binaries for systemd
export PATH="$HOME/.local/bin:$HOME/.antigravity/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

cd "$REPO_DIR"

# 1. Prevent duplicate runs on the same day (e.g., across multiple reboots)
if [[ -f "$LOCK_FILE" ]] && [[ "$(cat "$LOCK_FILE")" == "$TODAY" ]]; then
    log "Skills already generated for $TODAY. Skipping."
    exit 0
fi

# 2. Wait for internet connection (useful right after system boot)
for i in {1..30}; do
    if ping -c 1 -W 2 github.com &>/dev/null; then
        break
    fi
    sleep 5
done

log "Starting daily skill generation for $TODAY using $MODEL..."

# 3. Sync with remote
git pull --rebase origin main >> "$LOG_FILE" 2>&1 || true

# 4. Run Antigravity CLI in headless mode
PROMPT="You are the Daily Agent Skills Factory engine.
1. Inspect the existing 'skills/' directory (create it if missing) to avoid duplicates.
2. Follow the Anthropic Agent Skills specification (YAML frontmatter with lowercase hyphenated 'name' and clear 'description', followed by structured instructions, examples, and guidelines in SKILL.md).
3. Create exactly 5 new, practical, high-utility agent skills for today ($TODAY) under 'skills/<skill-name>/SKILL.md'.
4. Update the root README.md index table/list to include the 5 new skills.
Do not run git commands; only create and update the files."

if agy -p "$PROMPT" --model "$MODEL" >> "$LOG_FILE" 2>&1; then
    log "Antigravity CLI generation succeeded."
else
    log "ERROR: Antigravity CLI failed with exit code $?."
    exit 1
fi

# 5. Commit and push if there are changes
if [[ -n "$(git status --porcelain)" ]]; then
    git add -A
    git commit -m "feat(skills): add 5 daily agent skills for $TODAY" >> "$LOG_FILE" 2>&1
    git push origin main >> "$LOG_FILE" 2>&1
    echo "$TODAY" > "$LOCK_FILE"
    log "Successfully pushed 5 new skills for $TODAY to GitHub."
else
    log "No file changes detected. Nothing to push."
fi
