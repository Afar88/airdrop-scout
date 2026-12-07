#!/usr/bin/env bash
# Daily Airdrop Scout run, used by .github/workflows/daily-scout.yml (also runnable locally).
#
# - OPENROUTER_API_KEY set   -> full agent run on OpenRouter (scout + verifier subagent),
#                               writes briefs/<date>.md/.json/-verify.json and LATEST.md, marks seen.json.
# - OPENROUTER_API_KEY empty -> no-key tools-only mode (--dry-run): live Binance tools, no model;
#                               writes briefs/dry-run-<date>.md; seen.json is NOT changed.
# - NEAR_AI_API_KEY set      -> on an OpenRouter provider error (402/429/other) the Python run
#                               itself retries scout + verifier once on NEAR AI Cloud and logs
#                               which provider answered (no extra shell retry then).
# - OPENROUTER_API_KEY empty but NEAR_AI_API_KEY set -> the full agent runs on NEAR AI directly.
# - provider error (exit 2), no NEAR key -> one retry after SCOUT_RETRY_WAIT seconds (default 60).
# - model run still fails    -> falls back to the tools-only brief so the day still has one; exits 0
#                               but prints a warning (and FAILED=1 in $GITHUB_OUTPUT when present).
# - SCOUT_VERIFIER_PROVIDER=cortensor-portal + CORTENSOR_API_KEY -> verifier subagents on Cortensor
#                               Portal (slow: at most 2 checks, 300 s each, to fit the 30-min job and
#                               the free plan's 100 requests / 2 h). Without the key it is ignored.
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

PRIMARY=openrouter
if [ -z "${OPENROUTER_API_KEY:-}" ] && [ -n "${NEAR_AI_API_KEY:-}" ]; then
  PRIMARY=near-ai
  export SCOUT_PROVIDER=near-ai
  unset SCOUT_MODEL   # that is the OpenRouter model id; NEAR_AI_MODEL picks the NEAR one
  note "OPENROUTER_API_KEY is not set; running the full agent on NEAR AI Cloud (model=${NEAR_AI_MODEL:-openai/gpt-4.1-mini}) days=$DAYS"
elif [ -z "${OPENROUTER_API_KEY:-}" ]; then
  note "::warning::OPENROUTER_API_KEY secret is not set: running the no-key tools-only mode (--dry-run). No model was called, no verdicts were verified, and seen.json is unchanged. Add the repo secret OPENROUTER_API_KEY to get the full agent brief."
  echo "mode=tools-only" >> "$out"
  tools_only
  exit $?
fi

if [ "$PRIMARY" = openrouter ]; then
  export SCOUT_PROVIDER=openrouter
  note "Running the full agent: SCOUT_PROVIDER=openrouter model=${SCOUT_MODEL:-<preset default>} days=$DAYS fallback=$([ -n "${NEAR_AI_API_KEY:-}" ] && echo "near-ai:${NEAR_AI_MODEL:-openai/gpt-4.1-mini}" || echo none)"
fi
VERIFY_ARGS=()
case "${SCOUT_VERIFIER_PROVIDER:-}" in
  cortensor*|portal)
    if [ -n "${CORTENSOR_API_KEY:-}" ]; then
      VERIFY_ARGS=(--max-verify "${SCOUT_MAX_VERIFY:-2}" --verify-timeout "${SCOUT_VERIFY_TIMEOUT:-300}")
      note "Verifier on Cortensor Portal (model=${SCOUT_VERIFIER_MODEL:-oss-20b}, lite direct transport, max 2 checks)."
    else
      note "SCOUT_VERIFIER_PROVIDER=${SCOUT_VERIFIER_PROVIDER} but CORTENSOR_API_KEY is not set; the verifier stays on the scout's provider."
    fi;;
esac
run_agent() { "$PY" -m airdrop_scout --days "$DAYS" --timeout "${SCOUT_TIMEOUT:-600}" "${VERIFY_ARGS[@]}"; }
run_agent
rc=$?
if [ "$rc" -eq 2 ] && [ -z "${NEAR_AI_API_KEY:-}" ]; then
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
