# Building Blocks Tested

How Airdrop Scout is put together, which OpenMinion features each piece uses, and what worked
and what didn't. Details and repros for every "didn't" are in [WHAT_WE_LEARNED.md](WHAT_WE_LEARNED.md).

## Worked / didn't (openminion 0.1.22, 2026-12-01)

| Building block | Used for | Worked | Didn't / rough edge |
| --- | --- | --- | --- |
| Agent execution (`Agent.run`, `session_id`, `timeout_seconds`, `with`) | scout turn, one session per run | Real runs on OpenRouter and NEAR AI Cloud; clean close; per-run timeout raises `TurnTimeoutError` | Before 0.1.12 an internal error came back as `run_state="completed"` (§2, fixed by our PR #405) |
| Tools (`@tool`, `Annotated` args) | 3 read-only lookups the model calls | Tool loop, arg descriptions, URL-grounding guard | `from __future__ import annotations` broke `@tool` (§1, fixed by our PR #383); model/dataclass args arrived as dicts (§10a, fixed by our PR #436); aliased args rejected via `Agent.run` (#454, our PR #528 in review); results cut to 1,200 chars / 16 items with no doc (§6) |
| Permissions (`min_scope`) | mark lookups `READ_ONLY` | `min_scope="READ_ONLY"` skips the confirmation gate | On 0.1.22 a plain `@tool` needs approval, and with no `approval_callback` the turn "succeeds" with the approval prompt as its answer (§12) |
| Typed output (`output_type`, `AgentOutputValidationError.raw_text`) | `ScoutReport`, `Verification` | Validation and raw text on failure | The schema is never sent to the model; we put it in the run message (§5); `result.text` has an `"<agent>: "` prefix (§7) |
| Delegation (`openminion.subagent`) | verifier: one child per DO IT / MAYBE pick | Caught a real wrong DO IT (downgraded to MAYBE, NEAR AI run) | A tool-less subagent still sends ~7.9 KB of system context plus a freshness classifier call (§20) |
| Models / providers (`agents.json`, `config_path`, `agent_id`) | OpenRouter, NEAR AI Cloud, OpenAI, Ollama, Cortensor Portal | Any OpenAI-compatible host is a `base_url`; typed `ProviderError` with `status_code` drives the 402/429 fallback | Documented minimal config fails from the SDK (§3); Portal: 9 failed attempts on 2026-12-01; 2 of 2 low-reasoning lite checks passed on 2026-12-06 (§20–21) |
| Instructions | persona | Short persona works | `instructions` truncated to ~650–890 chars without warning (§4) |
| Diagnostics (`result.stats`, log level) | run logs in `runs/` | `runtime.log_level` silences the INFO flood | `stats` under-counted LLM calls on 0.1.10 (§8; all 7 counted on 0.1.22); the 100k-token turn budget ends a turn with plain text, not an exception (§12) |
| Memory | not used (own `seen.json`) | Turning it off saves one LLM call per run | n/a |
| Scheduling | GitHub Actions, not OpenMinion tasks | Daily job + tools-only fallback | n/a |

## How the pieces fit

```
             ┌──────────────── python -m airdrop_scout ────────────────┐
             │  .env → config.choose_provider() → config.write_config() │
             │  (project-local .openminion/agents.json, OPENMINION_HOME)│
             └───────────────┬──────────────────────────────────────────┘
                             │ Agent(config_path, agent_id="scout",
                             │       instructions, output_type=ScoutReport,
                             │       tools=[...], forced_tools=[list],
                             │       session_id=...)  with-block → close()
                             ▼
   ┌──────────────── OpenMinion runtime (0.1.22) ───────────────┐
   │ brain loop: freshness → tool calls → finalize → judge       │
   │ provider: portal | openrouter | openai | ollama | near-ai   │
   └───────┬───────────────────────────────┬─────────────────────┘
           │ @tool                         │ final JSON text
           ▼                               ▼
  tools.list_recent_campaigns(exchange=all|binance|okx|bitget|kucoin)  Agent._coerce_output → ScoutReport
  tools.fetch_campaign_details     (AgentOutputValidationError on failure)
  tools.check_seen                         │
           │                               ▼
  feeds → binance_feed (radar.py) | okx_feed | bitget_feed | kucoin_feed  brief.render (deadline UTC → WAT)
  timeutil.find_utc_times          briefs/YYYY-MM-DD.md, LATEST.md, .json
  memory.SeenStore ◄────────────── tools.mark_seen (app, after success)
                                           ▲
  for each DO_IT / MAYBE:                  │ verified verdicts + Verifier lines
  openminion.subagent(agent, tools=[fetch_campaign_details],
                      output_type=Verification)  → child.run(session_id=<run>-verify-<code>)
  verifier.reconcile: confirm or downgrade only; deadline passed → SKIP (Python)
```

| Block | File | OpenMinion feature | Notes |
| --- | --- | --- | --- |
| Binance feed | `airdrop_scout/binance_feed.py` | none | Reused from Airdrop Radar (MIT), plus detail fetch and body flattening |
| OKX / Bitget feeds | `airdrop_scout/okx_feed.py`, `bitget_feed.py`, `html_text.py` | none | Public JSON lists (no keys) + server-rendered article pages flattened with stdlib `html.parser`; US-site warning for OKX; copy-trading/maintenance posts dropped on Bitget |
| Feed router | `airdrop_scout/feeds.py` | none | `SCOUT_EXCHANGES`; one row shape with `exchange`; routes `fetch_campaign_details` by code/URL; codes double as seen.json keys (Binance bare for compatibility) |
| Tools | `airdrop_scout/tools.py` | `@tool(min_scope="READ_ONLY", idempotent=True)` (name, docstring, `Annotated` arg descriptions); the read-only scope is required on 0.1.22 to skip the confirmation gate | Dict outputs sized to OpenMinion's 1200-char / 16-item tool-message limits |
| Typed output | `airdrop_scout/models.py` | `output_type=` + `AgentOutputValidationError.raw_text` | Schema goes in the run message (not sent automatically) |
| Agent run | `airdrop_scout/agent.py` | `Agent`, `session_id`, `timeout_seconds`, `forced_tools`, context-manager close, `ProviderError` / `TurnTimeoutError` | Returns a `RunOutcome` instead of raising |
| Turn budget | `airdrop_scout/agent.py` | `OPENMINION_BRAIN_MAX_TOTAL_LLM_TOKENS` env override (0.1.22 default 100k tokens per turn) | Set to 300k (or `SCOUT_MAX_TOTAL_TOKENS`) before the runtime is built; budget exhaustion is reported as its own failure (exit 6) |
| Provider config | `airdrop_scout/config.py` | `config_path`, `agent_id`, provider blocks with `api_key_env`, `runtime.memory_enabled`, `runtime.log_level`, `OPENMINION_HOME` / `OPENMINION_DATA_ROOT` | Mirrors `openminion setup` presets; never writes secrets |
| Provider fallback | `airdrop_scout/agent.py` (`run_scout(fallback=...)`), `config.fallback_choice` | a second project-local config (`agents-near-ai.json`, OpenMinion `openai` provider block with NEAR AI Cloud `base_url` + `api_key_env=NEAR_AI_API_KEY`) and a fresh `Agent`; `ProviderError.details["status_code"]` | On a scout `ProviderError` the whole run retries once on NEAR AI; verifier-only provider errors re-verify just those campaigns (a never-run NEAR `Agent` lends its runtime to `subagent`). Provider recorded in the report JSON |
| Verifier | `airdrop_scout/verifier.py` | `subagent(parent, instructions, tools, output_type, timeout_seconds)` (package root, 0.1.22), typed `Verification` output, per-campaign `session_id` | Child shares the parent runtime; only `fetch_campaign_details`; Python clamps the result to confirm/downgrade |
| Lite verifier (Portal) | `verifier.verify_report(mode="lite")`, `config.verifier_mode`, `build_config(lite=True)` | `subagent(..., tools=[], output_type=Verification)` on its own parent `Agent`; provider block `timeout_seconds` 118 + `max_tokens` 3000 | Python pre-fetches and trims the announcement (≤600 chars); auto on `cortensor-portal`. Default transport since 2026-12-07 is `SCOUT_LITE_TRANSPORT=direct` (plain HTTP, not SDK; the one that passed); `sdk` keeps the `subagent` path. Real Portal runs: none passed on 2026-12-01; on 2026-12-06 the direct transport with `SCOUT_LITE_REASONING=low` passed 2 of 2 (46 s, 65 s) (WHAT_WE_LEARNED §21) |
| Memory | `airdrop_scout/memory.py` | none (OpenMinion memory off on purpose) | JSON seen-store, capped at 1000 codes |
| Brief | `airdrop_scout/brief.py` | none | WAT conversion in Python, not by the model |
| Dry run | `airdrop_scout/dryrun.py` | calls the decorated tools directly | Keyword heuristics; no model |
| Offline provider | `tests/mock_openai.py` | real `Agent` against a scripted `/v1/chat/completions` | Proves wiring, tool loop and error types without a key |
| Daily job | `.github/workflows/daily-scout.yml`, `scripts/daily_run.sh` | the same CLI (`SCOUT_PROVIDER=openrouter`) | No secret → `--dry-run` tools-only brief; optional `NEAR_AI_API_KEY` secret → in-run NEAR fallback (no shell retry then), or NEAR as primary if only that key exists; failed run → tools-only fallback; bot commit to `main` |
| Telegram | `scripts/send_telegram.py` (workflow step after the commit) | none | stdlib `urllib`; reads `briefs/<date>.json` or `dry-run-<date>.json`; skipped without `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`; `continue-on-error` |
| Repros | `repro/*.py` | none | Upstream bug reports (see WHAT_WE_LEARNED.md) |

## What changed from 0.1.10 to 0.1.22 (2026-12-01)

| Building block | 0.1.10 | 0.1.22 | What we changed |
| --- | --- | --- | --- |
| `@tool` risk | any decorated tool ran freely | a plain `@tool` is a local write with unknown reversibility; the default action policy asks for confirmation and, with no `approval_callback`, the turn ends on the prompt text | `min_scope="READ_ONLY", idempotent=True` on the three lookup tools |
| Turn budget | no token cap we hit | 100,000 LLM tokens per turn, summed over all calls; going over ends the turn with a plain-text reply, not an exception | env `OPENMINION_BRAIN_MAX_TOTAL_LLM_TOKENS=300000`, plus a `budget` failure kind |
| Internal LLM calls | memory extraction (we turned it off) | extra structured calls per turn: freshness classifier, finalization status, closure judgment (3 of the 7 calls in our mock run) | none; counted in `stats.llm_calls` and the budget |
| Prompt layout | run message was the first user message | a `CURRENT TASK: ...` user message comes first | test now finds the run message among user messages |
| Public root API | `Agent`, `tool`, errors, `APIRuntime`, `OpenMinionConfig` | adds `Handoff` and `subagent` exports | `subagent` now powers the verifier |
| `openminion setup` presets | top-level `providers` block | same values, stored per agent under `model_connections`; new `cortensor-router` preset | none; our generated config still loads |
| Still the same | identity block truncation (#4), schema not sent for `output_type` (#5), `"<agent>: "` text prefix (#7) | re-checked with the mock server | none |

## Next blocks (not built yet)

- [x] First Cortensor Portal check that passes validation (2026-12-06: 2 of 2 with low reasoning, 46.4 s and 64.8 s). Before that: On 2026-12-01: 9 attempts (full and lite, oss-20b/qwen/gemma4); the best was a real oss-20b verdict over the direct transport in 97.2 s that failed validation on a copied placeholder, fixed after the run but not re-run (WHAT_WE_LEARNED §19–20).
- [ ] A/B the same day on OpenRouter `openai/gpt-4.1-mini` vs Cortensor `oss-20b` (`SCOUT_PROVIDER` switch only).
- [ ] `run_stream(on_delta=...)` progress output for long Cortensor runs.
- [x] A verifier agent that double-checks DO_IT / MAYBE verdicts against the announcement text (`openminion.subagent`, 2026-12-01).
- [x] Daily schedule: `.github/workflows/daily-scout.yml` (three off-peak tries a day, 10:17 / 12:47 / 15:23 UTC, skipping once a run succeeded that day; changed 2026-12-02 after GitHub dropped the first scheduled run) commits the dated brief and `seen.json` (2026-12-01).
- [x] Provider fallback OpenRouter → NEAR AI Cloud on 402/429/provider errors, recorded in the report (2026-12-01).
- [x] OKX and Bitget feeds beside Binance, `exchange` field, seen keys `exchange:id` (2026-12-01).
- [x] Daily brief summary to Telegram (2026-12-01).
- [x] Country rule: `SCOUT_COUNTRY` / `--country` (default global); `region` field replaces `nigeria` (old briefs still load); a campaign is skipped for region only when it excludes the chosen country (2026-12-01).
- [x] Verifier on another provider: `SCOUT_VERIFIER_PROVIDER` (e.g. Cortensor Portal) via a second parent `Agent` + `openminion.subagent`; real Portal attempts on 2026-12-01 hit HTTP 504/502, so it is opt-in (2026-12-01).
- [x] Portal-friendly verifier: `SCOUT_VERIFIER_MODE=lite` (pre-fetched trimmed text, `tools=[]`, small JSON, 110 s client timeout, `max_tokens`), auto on Portal, plus a `direct` transport fallback (2026-12-01). Built and tested offline; on real Portal it hasn't returned a valid answer yet.
- [x] KuCoin feed (`api.kucoin.com/api/v3/announcements`, activities), seen key `kucoin:<annId>` (2026-12-01).
- [ ] Bybit feed once a non-geo-blocked route exists (API answers 403 from US IPs).
- [x] Upstream: items 1, 2 and 10a reported and fixed (#376 → PR #383, #384 → PR #405, #435 → PR #436, all merged); #454 → PR #528 in review.
- [ ] Upstream: open issues for items 3–8 in WHAT_WE_LEARNED.md (minimal config, instruction truncation, schema not sent, tool-result limits, text prefix, stats).
