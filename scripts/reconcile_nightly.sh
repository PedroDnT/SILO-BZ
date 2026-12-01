#!/usr/bin/env bash
# Nightly: run the reconciliation suite; only when red, ask `claude -p` to trace and
# open draft PRs; then post the summary. Setup: docs/reference/RECONCILIATION.md.
set -uo pipefail

REPO=$(cd "$(dirname "$0")/.." && pwd)
ENV_FILE="${RECON_ENV_FILE:-$HOME/.config/silo-recon/env}"
LOG_DIR="${RECON_LOG_DIR:-$HOME/Library/Logs/silo-reconcile}"
DAY=$(date +%F)
START=$(date -u +%FT%TZ)
mkdir -p "$LOG_DIR"
SUMMARY="$LOG_DIR/summary-$DAY.md"

die() { echo "reconcile $DAY: RED, not run: $1" | tee "$SUMMARY" >&2; exit 2; }

cd "$REPO" || die "no repo"
# A dedicated clone: no .env for the agent to reach, no other session's checkout.
if [ -e .env ] || [ -e .env.local ]; then die "$REPO has a .env file; use a dedicated clone"; fi
[ -z "$(git status --porcelain)" ] || die "$REPO is not clean"
[ -f "$ENV_FILE" ] || die "missing $ENV_FILE"
# shellcheck disable=SC1090
. "$ENV_FILE"
[ -n "${SILO_RECON_DATABASE_URL:-}" ] || die "SILO_RECON_DATABASE_URL is not set"
git fetch -q origin main && git switch -q --detach origin/main || die "cannot update to origin/main"

run_suite() { # $1 = xml, $2 = log. The write-role override is never honoured here.
  env -u SILO_RECON_ALLOW_WRITE_ROLE -u SILO_RECON_SNAPSHOT -u POSTGRES_URL \
    SILO_RECON_DATABASE_URL="$SILO_RECON_DATABASE_URL" \
    .venv/bin/python -m pytest tests/reconciliation -q --tb=short --junitxml="$1" >"$2" 2>&1
}

XML="$LOG_DIR/$DAY.xml"
OUT="$LOG_DIR/$DAY.pytest.log"
rm -f "$XML"
run_suite "$XML" "$OUT"
TABLE=$(.venv/bin/python scripts/reconcile_summary.py "$XML")
STATUS=$?

AGENT="not needed"
if [ "$STATUS" -ne 0 ] && [ -f "$XML" ]; then
  if { cat scripts/reconcile/prompt.md; echo; echo "$TABLE"; tail -n 150 "$OUT"; } |
    env -u POSTGRES_URL -u DATABASE_URL -u SUPABASE_ACCESS_TOKEN -u SILO_RECON_DATABASE_URL \
      CLAUDE_CODE_DISABLE_SHIP=1 claude -p \
      --restricted --tools "Bash,Read,Edit,Write,Grep,Glob" --strict-mcp-config \
      --settings scripts/reconcile/agent-settings.json \
      --permission-mode dontAsk --permission-prompts none \
      --max-budget-usd "${RECON_MAX_USD:-5}" >"$LOG_DIR/$DAY.agent.log" 2>&1; then
    AGENT="finished"
  else
    AGENT="FAILED (see $LOG_DIR/$DAY.agent.log)"
  fi
fi

PRS=$(gh api 'repos/PedroDnT/SILO-BZ/pulls?state=open&per_page=100' --jq \
  ".[] | select((.head.ref | startswith(\"agent/recon-\")) and .created_at >= \"$START\") | \"- \" + .html_url") ||
  PRS="- unknown: GitHub query failed"

{
  echo "## Reconciliation $DAY"
  echo "$TABLE"
  echo
  echo "Agent: $AGENT"
  echo "PRs opened:"
  echo "${PRS:-- none}"
} | tee "$SUMMARY"

# The script posts, not the agent. Without RECON_ISSUE the file is the summary.
if [ -n "${RECON_ISSUE:-}" ]; then
  gh api "repos/PedroDnT/SILO-BZ/issues/$RECON_ISSUE/comments" -F body=@"$SUMMARY" --silent ||
    echo "posting to issue $RECON_ISSUE failed" >&2
fi
exit "$STATUS"
