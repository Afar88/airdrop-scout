#!/usr/bin/env bash
# Daily Airdrop Scout run, used by .github/workflows/daily-scout.yml (also runnable locally).
#
# - OPENROUTER_API_KEY set   -> full agent run on OpenRouter (scout + verifier subagent),
#                               writes briefs/<date>.md/.json/-verify.json and LATEST.md, marks seen.json.
# - OPENROUTER_API_KEY empty -> no-key tools-only mode (--dry-run): live Binance tools, no model;
#                               writes briefs/dry-run-<date>.md; seen.json is NOT changed.
# - provider error (exit 2)  -> one retry after SCOUT_RETRY_WAIT seconds (default 60).
# - model run still fails    -> falls back to the tools-only brief so the day still has one; exits 0
#                               but prints a warning (and FAILED=1 in $GITHUB_OUTPUT when present).
# Never prints the key.
set -uo pipefail
cd "$(dirname "$0")/.."

DAYS="${SCOUT_DAYS:-2}"
PY="${PYTHON:-python}"
out="${GITHUB_OUTPUT:-/dev/null}"
summary="${GITHUB_STEP_SUMMARY:-/dev/null}"
note() { echo "$*"; echo "$*" >> "$summary"; }

tools_only() {
  "$PY" -m airdrop_scout --dry-run --days "$DAYS" --no-mark-seen
}

if [ -z "${OPENROUTER_API_KEY:-}" ]; then
  note "::warning::OPENROUTER_API_KEY secret is not set: running the no-key tools-only mode (--dry-run). No model was called, no verdicts were verified, and seen.json is unchanged. Add the repo secret OPENROUTER_API_KEY to get the full agent brief."
  echo "mode=tools-only" >> "$out"
  tools_only
  exit $?
fi

export SCOUT_PROVIDER=openrouter
note "Running the full agent: SCOUT_PROVIDER=openrouter model=${SCOUT_MODEL:-<preset default>} days=$DAYS"
run_agent() { "$PY" -m airdrop_scout --days "$DAYS" --timeout "${SCOUT_TIMEOUT:-600}"; }
run_agent
rc=$?
if [ "$rc" -eq 2 ]; then
  # Provider error (often a free-model 429 upstream): one retry after a pause.
  note "Provider error (exit 2); retrying once in ${SCOUT_RETRY_WAIT:-60}s."
  sleep "${SCOUT_RETRY_WAIT:-60}"
  run_agent
  rc=$?
fi
if [ "$rc" -eq 0 ]; then
  echo "mode=agent" >> "$out"
  note "Agent run OK (exit 0)."
  exit 0
fi
note "::warning::Agent run failed with exit $rc (2 provider error, 3 timeout, 4 bad JSON, 6 token budget). Falling back to the no-key tools-only brief; seen.json is unchanged."
echo "mode=tools-only-fallback" >> "$out"
echo "FAILED=1" >> "$out"
tools_only
