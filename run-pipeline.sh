#!/bin/bash
# IdeaForge Pipeline Runner
#
# Runs the full IdeaForge pipeline:
# 1. harvest -> score -> classify
#    (the HN-Algolia synthesize step was retired 2026-05-12 — CLEANUP-A
#    Scope 4. Ideas now arrive via research-agents/idea-surfacer writing
#    directly into ideaforge.db with status='unscored'.)
# 2. Generate HTML report
# 3. Upload report to Google Drive via rclone
#
# Usage:
#   ./run-pipeline.sh              # Full pipeline
#   ./run-pipeline.sh --dry-run    # Skip API calls and upload

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCK_FILE="/tmp/ideaforge-pipeline.lock"
LOG_PREFIX="[IdeaForge]"
DRY_RUN=false

if [[ "${1:-}" == "--dry-run" ]]; then
    DRY_RUN=true
fi

# --- Lock file to prevent overlapping runs ---
if [[ -f "$LOCK_FILE" ]]; then
    LOCK_PID=$(cat "$LOCK_FILE" 2>/dev/null || echo "")
    if [[ -n "$LOCK_PID" ]] && kill -0 "$LOCK_PID" 2>/dev/null; then
        echo "$LOG_PREFIX Another pipeline run is active (PID $LOCK_PID). Exiting."
        exit 1
    else
        echo "$LOG_PREFIX Stale lock file found (PID $LOCK_PID not running). Removing."
        rm -f "$LOCK_FILE"
    fi
fi

# Write lock
echo $$ > "$LOCK_FILE"
trap 'rm -f "$LOCK_FILE"' EXIT

# --- Source shared env for cron context ---
if [[ -f "$HOME/.env.shared" ]]; then
    set -a
    source "$HOME/.env.shared"
    set +a
fi

echo "============================================================"
echo "  $LOG_PREFIX Pipeline Run"
echo "  $(date '+%Y-%m-%d %H:%M:%S')"
echo "  Dry run: $DRY_RUN"
echo "============================================================"

# --- Activate venv ---
cd "$SCRIPT_DIR"
source .venv/bin/activate

# --- Step 1: Run full pipeline ---
echo ""
echo ">>> Step 1: IdeaForge Pipeline (harvest -> score -> classify)"
echo "------------------------------------------------------------"
if [[ "$DRY_RUN" == true ]]; then
    echo "$LOG_PREFIX [DRY RUN] Skipping pipeline API calls"
    ideaforge status
else
    ideaforge run
fi

# --- Step 2: Generate HTML report ---
echo ""
echo ">>> Step 2: Generate HTML Report"
echo "------------------------------------------------------------"
python scripts/generate_report.py
echo "$LOG_PREFIX Report generated at data/report.html"

# --- Step 3: Upload to Google Drive ---
echo ""
echo ">>> Step 3: Upload to Google Drive"
echo "------------------------------------------------------------"
DATED_NAME="ideaforge-report-$(date '+%Y-%m-%d').html"
if [[ "$DRY_RUN" == true ]]; then
    echo "$LOG_PREFIX [DRY RUN] Would upload data/report.html to gdrive:"
    echo "$LOG_PREFIX [DRY RUN] Would upload dated copy as $DATED_NAME"
else
    if command -v rclone &>/dev/null; then
        rclone copy data/report.html gdrive: --log-level INFO
        cp data/report.html "data/$DATED_NAME"
        rclone copy "data/$DATED_NAME" gdrive:ideaforge-reports/ --log-level INFO
        rm -f "data/$DATED_NAME"
        echo "$LOG_PREFIX Uploaded to Google Drive"
    else
        echo "$LOG_PREFIX WARNING: rclone not found, skipping upload"
    fi
fi

echo ""
echo "$LOG_PREFIX Pipeline complete at $(date '+%Y-%m-%d %H:%M:%S')"
