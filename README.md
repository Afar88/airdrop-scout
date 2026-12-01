# Airdrop Scout 🛰️

An **OpenMinion** agent that reads new Binance, OKX and Bitget campaign announcements every day
and tells one user in Nigeria which ones are actually worth doing: **free or
under $1, no trading volume, open to Nigeria**. For each one it pulls out the
steps, the reward, the deadline (in **WAT**) and any red flags, and returns a
typed report that becomes a short daily markdown brief.

Built for **Cortensor Hackathon #5**. Runs on Cortensor Portal (`oss-20b`),
OpenRouter, OpenAI or a local Ollama model, chosen by environment variables.

**▶ Demo video (2 min):** https://www.youtube.com/watch?v=a2f2aSxvz9E

> Read-only. It never signs in, touches a wallet, or places a trade. Not financial advice.

## ⏱️ How to test in 2 minutes

No time to install? Watch the [2-minute demo](https://www.youtube.com/watch?v=a2f2aSxvz9E). Otherwise (Python 3.11+):

```bash
git clone https://github.com/Afar88/airdrop-scout && cd airdrop-scout
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
python -m airdrop_scout --dry-run --days 3 --no-mark-seen   # no key: live Binance tools, no model
pytest -q                                                   # 92 offline tests, incl. a real OpenMinion Agent + verifier subagent vs a local mock server
# Full agent run with a FREE key (https://openrouter.ai/keys) and a free model:
SCOUT_PROVIDER=openrouter OPENROUTER_API_KEY=sk-or-... SCOUT_MODEL=google/gemma-4-31b-it:free python -m airdrop_scout --days 2 --no-mark-seen
# Optional backup: add NEAR_AI_API_KEY=... (https://cloud.near.ai) and a 402/429 from OpenRouter retries once on NEAR AI Cloud
```

You should see a markdown brief printed and saved to `briefs/`: this week's Binance campaigns sorted into **DO IT / MAYBE / Skipped**, with cost, trading-volume and Nigeria checks and deadlines in WAT, and a **Verifier** line under each DO IT / MAYBE from a second OpenMinion agent that re-read the announcement. No-key alternative: a local [Ollama](https://ollama.com) with `SCOUT_PROVIDER=ollama` (pulls nothing itself; run `ollama pull llama3.1` first).

---

## Quick start

```bash
cd airdrop-scout
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt          # openminion==0.1.22, pydantic, pytest

# 1) No key needed: run the tools against live Binance with no model call
python -m airdrop_scout --dry-run --days 3

# 2) With a model (pick one)
export SCOUT_PROVIDER=cortensor-portal CORTENSOR_API_KEY=...   # Cortensor Portal, oss-20b
# export SCOUT_PROVIDER=openrouter OPENROUTER_API_KEY=...       # openai/gpt-4.1-mini
# export SCOUT_PROVIDER=openai OPENAI_API_KEY=...               # gpt-4.1-mini
# export SCOUT_PROVIDER=ollama                                  # llama3.1 on 127.0.0.1:11434
python -m airdrop_scout --days 2
```

You can also put the variables in `.env` (copy `.env.example`); real environment variables win.

**Exchanges.** `SCOUT_EXCHANGES` (default `binance,okx,bitget`) picks the feeds. All are public, no keys:
Binance CMS article API; Bitget `api.bitget.com/api/v2/public/annoucements` + its server-rendered article
pages; OKX `/api/v5/support/announcements` + its help pages. Every item carries `exchange`; codes are
the Binance 32-hex code (unchanged, so old `seen.json` files still match), `okx:<slug>` or
`bitget:<id>`, and those codes are the `seen.json` keys. OKX answers a US IP (this sandbox, GitHub
runners) with the OKX US site, which has no global "Latest events"; the brief shows a warning and
`OKX_HOST` picks another site. **Bybit is not included:** its API is geo-blocked (HTTP 403 from
CloudFront) for the sandbox and US runners. Details in WHAT_WE_LEARNED.md §16.

Output:

| File | What it is |
| --- | --- |
| `briefs/YYYY-MM-DD.md`, `briefs/LATEST.md` | The daily brief (DO IT / MAYBE first, then skipped) |
| `briefs/YYYY-MM-DD.json` | The validated `ScoutReport` |
| `briefs/YYYY-MM-DD-verify.json` | One record per verified campaign: original and final verdict, confirmed / downgraded / unverified, reason, per-aspect checks |
| `briefs/failed-YYYY-MM-DD.txt` | Raw model reply when it failed schema validation |
| `seen.json` | Campaign codes already briefed, so tomorrow only shows new ones |

CLI flags: `--days N`, `--timeout S` (per-run deadline; default 900 s on Cortensor, 300 s otherwise),
`--max-details N` (announcements the agent may open), `--session ID`, `--no-force-list`,
`--no-mark-seen`, `--out DIR`, `--env-file PATH`, `--dry-run`, `--no-verify`, `--max-verify N` (default 5),
`--verify-timeout S` (per campaign; default 600 s on Cortensor, 120 s otherwise).

`SCOUT_MAX_TOTAL_TOKENS` (default 300000) sets OpenMinion's per-turn LLM token budget; see below.

Exit codes: `0` ok · `1` no key/config · `2` `ProviderError` · `3` `TurnTimeoutError` · `4` `AgentOutputValidationError` · `6` OpenMinion turn token budget exhausted.

## Daily auto-run (GitHub Actions)

[`.github/workflows/daily-scout.yml`](.github/workflows/daily-scout.yml) runs every day at
**10:30 UTC (11:30 WAT)** and on demand (Actions → daily-scout → Run workflow). It installs
`requirements.txt` on Python 3.12 and runs [`scripts/daily_run.sh`](scripts/daily_run.sh):

- With the repo secret **`OPENROUTER_API_KEY`**: the full agent on OpenRouter (scout + verifier),
  then a bot commit of `briefs/<date>.md`, `.json`, `-verify.json`, `LATEST.md` and the updated
  `seen.json` to `main`. The model defaults to the free `google/gemma-4-31b-it:free`; set the repo
  variable `SCOUT_MODEL` (for example `openai/gpt-4.1-mini`, which needs OpenRouter credits) to change it.
  A provider error gets one retry after 60 s; if the run still fails, the job falls back to the
  tools-only brief and logs a warning.
- **Without the secret**: it runs the no-key tools-only mode (`--dry-run`), says so in the job log
  and summary, and commits `briefs/dry-run-<date>.md`. `seen.json` is not changed in that mode.

To turn on the full run, add the secret under Settings → Secrets and variables → Actions →
New repository secret, name `OPENROUTER_API_KEY`. The workflow never creates or prints it.

Optional Telegram: add the repository secrets **`TELEGRAM_BOT_TOKEN`** (from @BotFather) and
**`TELEGRAM_CHAT_ID`**. After the commit step, [`scripts/send_telegram.py`](scripts/send_telegram.py)
(stdlib only) posts a short plain-text summary: campaigns found per exchange, each DO IT item (name,
what to do, reward, deadline in WAT, link), MAYBE and skipped counts, and the mode (AI, AI via NEAR
fallback, or tools-only). Long messages are split under 4000 characters. Unset → skipped silently;
a Telegram error only logs a warning and never fails the job.

Optional backup provider: add a second repository secret named **`NEAR_AI_API_KEY`** (a NEAR AI
Cloud key from https://cloud.near.ai). When OpenRouter answers 402 (no credit), 429 (rate limit)
or another provider error, the run retries scout + verifier once on NEAR AI Cloud
(`https://cloud-api.near.ai/v1`, model `openai/gpt-4.1-mini`, repo variable `NEAR_AI_MODEL` to change)
and the brief says which provider answered. Without it, nothing changes.
`seen.json` stays git-ignored for local runs; the job adds it with `git add -f`.

## How OpenMinion is used

OpenMinion is the core. Everything goes through its public API (`openminion`
package root only; no `openminion.modules.*` imports in app code):

| Need | OpenMinion API used | Where |
| --- | --- | --- |
| Model-callable Python tools | `@tool(min_scope="READ_ONLY", idempotent=True)` (needed on 0.1.22 so the default action policy doesn't ask for confirmation) on `list_recent_campaigns(days, offset)`, `fetch_campaign_details(url_or_code, max_chars)`, `check_seen(code)` (+ `mark_seen(code)`, which the app calls itself) | `airdrop_scout/tools.py` |
| Agent with tools | `Agent(tools=[...], forced_tools=["list_recent_campaigns"], instructions=...)` | `airdrop_scout/agent.py` |
| Typed output | `Agent(output_type=ScoutReport)` → `result.output` (Pydantic) | `airdrop_scout/models.py` |
| Second agent (verifier) | `openminion.subagent(agent, instructions=..., tools=[fetch_campaign_details], output_type=Verification, timeout_seconds=...)`, run with its own `session_id` per campaign | `airdrop_scout/verifier.py` |
| Explicit session | `Agent(session_id="airdrop-scout-<timestamp>")` or `--session` | `agent.py` |
| Per-run deadline | `agent.run(..., timeout_seconds=...)` | `agent.py` |
| Clean shutdown | `with Agent(...) as agent:` closes the runtime it created | `agent.py` |
| Failure handling | `except ProviderError` (`code`, `message`, `details`), `TurnTimeoutError`, `AgentOutputValidationError` (`raw_text`) | `agent.py` |
| Turn token budget | `OPENMINION_BRAIN_MAX_TOTAL_LLM_TOKENS` (0.1.22 default 100,000 per turn; the scout sets 300,000 unless you set it) | `agent.py` |
| Provider switching | project-local `agents.json` passed as `Agent(config_path=..., agent_id="scout")`; `OPENMINION_HOME` / `OPENMINION_DATA_ROOT` isolate state | `airdrop_scout/config.py` |

What the agent does on each run:

1. Calls `list_recent_campaigns` (forced on the first step) and skips anything already in `seen.json`.
2. Opens the announcements that could fit with `fetch_campaign_details`. The tool returns the
   text in chunks, every `(UTC)` timestamp already converted to WAT, the eligibility lines
   (regions, KYC, minimums, holding, volume) and whether Nigeria is mentioned.
3. Gives each campaign a verdict (`DO_IT` / `MAYBE` / `SKIP`), with cost, trading volume,
   Nigeria status, steps, reward, `deadline_utc` and red flags, and returns JSON that
   OpenMinion checks against `ScoutReport`.
4. **Verifier pass.** For every DO_IT and MAYBE, a second agent made with `openminion.subagent(...)`
   (same runtime, its own session, only `fetch_campaign_details` as a tool) re-reads the announcement
   and returns a typed `Verification`: confirm or downgrade, with a reason and checks for cost,
   trading volume, KYC, Nigeria and deadline. Python lets it only confirm or downgrade, never upgrade,
   and downgrades to SKIP itself if the deadline has passed. If a verifier call fails, that campaign
   is marked "not verified" and keeps its verdict; the brief is still written.
5. The app converts `deadline_utc` to WAT in Python (so the model never does time arithmetic),
   writes the brief (with the verified verdicts and a Verifier line), and marks the campaigns as seen.

Provider presets (copied from what `openminion setup --provider <id> --no-chat` writes; checked again on 0.1.22,
where the values are unchanged but setup now stores them per agent under `model_connections`
with `provider_config_overrides`. The top-level `providers` block the scout writes still loads.
0.1.22 also adds a `cortensor-router` preset for a local Cortensor router, not used here):

| `SCOUT_PROVIDER` | OpenMinion provider block | Model | Endpoint | Key env |
| --- | --- | --- | --- | --- |
| `cortensor-portal` | `openai` (OpenAI-compatible) | `oss-20b` | `https://api.cortensor.app/v1` | `CORTENSOR_API_KEY` |
| `openrouter` | `openrouter` | `openai/gpt-4.1-mini` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
| `openai` | `openai` | `gpt-4.1-mini` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| `ollama` | `ollama` | `llama3.1` | `http://127.0.0.1:11434` | none |
| `near-ai` (also the fallback) | `openai` (OpenAI-compatible) | `openai/gpt-4.1-mini` | `https://cloud-api.near.ai/v1` | `NEAR_AI_API_KEY` |

**Provider fallback.** With `NEAR_AI_API_KEY` set, a `ProviderError` on the primary scout turn
(402, 429, 5xx or any other provider error) re-runs scout + verifier once on NEAR AI; if only some
verifier subagents hit a provider error, just those campaigns are re-verified on NEAR AI. Timeouts,
bad JSON and the token budget never fall back. The log prints `[provider] answered by ...`, the
brief header names the model, and `briefs/<date>.json` gets `provider` and `provider_attempts`
(each verify record gets `provider`). `NEAR_AI_MODEL` / `NEAR_AI_BASE_URL` override; `SCOUT_FALLBACK=0` turns it off.

`SCOUT_MODEL` and `SCOUT_BASE_URL` override the model and endpoint. Secrets are never written
to `agents.json`; only `api_key_env` names are.

## Tests

```bash
pytest              # 92 offline tests: tools, parsing, WAT conversion, config, brief, CLI,
                    # and a real OpenMinion Agent against a scripted local OpenAI-compatible server
pytest -m live      # 2 tests against the real Binance API
```

`tests/test_agent_mock.py` runs the real `openminion.Agent` (no mocks inside OpenMinion)
against `tests/mock_openai.py`, a scripted `/v1/chat/completions` server. It checks the
tool-call loop (list → fetch → final JSON), that our tool schemas reach the provider,
typed output, and that `ProviderError`, `TurnTimeoutError` and `AgentOutputValidationError`
each show up as the documented type. `tests/test_verifier.py` runs the real `openminion.subagent`
verifier against the same server in four modes (confirm, downgrade, attempted upgrade, bad JSON)
plus unit tests for the confirm-or-downgrade rules. It is not a model, so it says nothing about how well
a model judges campaigns.

## Status

- ✅ **More exchanges (2026-12-01):** OKX and Bitget feeds beside Binance, offline tests from saved
  responses. Real tools-only smoke run (`--dry-run --days 3`): **Binance 9, Bitget 3, OKX 0**
  (OKX served its US site to this IP, flagged in the brief); Bybit blocked (403), skipped.
  Log: [`runs/2026-12-01-exchanges-smoke.log`](runs/2026-12-01-exchanges-smoke.log).
- ✅ **NEAR AI fallback (2026-12-01):** 71 offline tests pass (mocked 402 and 429 → NEAR used; NEAR also
  failing; verifier-only 402 → re-verify on NEAR; no NEAR key → tools-only path). Real run, `--days 3`:
  OpenRouter `google/gemma-4-31b-it:free` answered HTTP 429, the run retried on NEAR AI Cloud
  `openai/gpt-4.1-mini`, which finished scout + verifier in 159 s (7 LLM calls, ~84k input tokens).
  **The verifier returned a real verdict: DO IT → MAYBE (downgraded)** on Binance "Word of the Day"
  because part of the reward needs trading volume. An earlier attempt with NEAR's
  `z-ai/glm-5.3-flash` timed out at 300 s. Log + brief + report: [`runs/2026-12-01-near-fallback.log`](runs/2026-12-01-near-fallback.log).
- ✅ **2026-12-01: upgraded to `openminion==0.1.22`** (from 0.1.10). 47 offline + 2 live tests pass.
  Two changes in 0.1.22 broke the agent and were fixed in app code (details in
  [WHAT_WE_LEARNED.md §12](WHAT_WE_LEARNED.md)): plain `@tool` functions now need
  `min_scope="READ_ONLY"` or the turn stops on a confirmation prompt, and a new 100k-token
  per-turn budget ended the real run early, so the scout raises it to 300k.
- ✅ **Real run on 0.1.22 (2026-12-01):** `openai/gpt-4.1-mini` on OpenRouter, `--days 3`.
  8 campaigns: 1 DO IT (Binance "Word of the Day" quiz), 7 SKIP (trading volume, deposits,
  collateral listings). 7 LLM calls, 9 tool calls, ~84k input tokens, 88 s, under $0.04.
  The first attempt, before the budget fix, stopped at 41 s on the token budget. Log, brief and
  report: [`runs/`](runs/).
- ✅ **Verifier subagent (2026-12-01):** 59 offline tests pass. Real run with `gpt-4.1-mini`:
  the scout finished (8 campaigns, 1 DO IT, 7 SKIP) and the verifier subagent ran on the DO IT;
  its real OpenRouter call returned HTTP 402 because the account ran out of credits, so the brief
  marked it "not verified" and still finished (exit 0). Two retries on the free
  `google/gemma-4-31b-it:free` hit upstream 429s. A verified real-model verdict still needs a
  funded key or a quieter free-model window. Log: [`runs/2026-12-01-verifier.log`](runs/2026-12-01-verifier.log).
- ✅ **Daily auto-run (2026-12-01):** workflow added (10:30 UTC daily + manual). Both script paths
  tested locally: no key → tools-only brief with a warning; failing provider → fallback brief.
  ⏳ The full daily agent run needs the `OPENROUTER_API_KEY` repo secret to be added by the owner.
- ✅ **First real-model run (2026-10-24):** `google/gemma-4-31b-it:free` on OpenRouter.
  The forced tool call worked, the `ScoutReport` JSON validated on the first try, and the
  run took about 30 s using 2 free requests. That day both new campaigns were trading
  competitions, so it correctly returned SKIP for both. See
  [`briefs/2026-10-24.md`](briefs/2026-10-24.md) and
  [WHAT_WE_LEARNED.md §11](WHAT_WE_LEARNED.md).
- ✅ A real OpenMinion `ProviderError(AUTH_ERROR)` from **Cortensor Portal** with a placeholder
  key, which shows the config reaches the real endpoint.
- ⏳ Cortensor Portal (`oss-20b`) and Gemma4-on-Portal runs wait on Portal access.

## Upstream contributions (OpenMinion)

| What | Link | State |
| --- | --- | --- |
| Bug: `@tool` fails with `from __future__ import annotations` + `Annotated` args | [openminion#376](https://github.com/openminion/openminion/issues/376) | Confirmed by a maintainer, fixed |
| Fix PR for #376 (resolve hints with `get_type_hints(include_extras=True)`, regression tests, changelog) | [openminion#383](https://github.com/openminion/openminion/pull/383) | ✅ Approved and merged into `dev` (2026-10-24) |
| Bug: `Agent.run` returns `run_state="completed"` on an internal runtime error | [openminion#384](https://github.com/openminion/openminion/issues/384) | Confirmed by a maintainer; fixed and released in [v0.1.12](https://github.com/openminion/openminion/releases/tag/v0.1.12); installed-package verification posted on the issue 2026-10-27 at the maintainer's request; 2026-10-29 re-run on published 0.1.15 with the self-contained, asserting harness in [`verify/`](verify/) (fatal/recoverable/success, timeout, cancellation and approval-pause checks: 9/10 pass; cancelling during an approval wait is sometimes persisted as `completed`, also on 0.1.12, minimal repro in `verify/repro_cancel_during_approval.py`) |
| Fix PR for #384 (a fatal runtime error now returns `run_state="failed"` with its structured error; recoverable tool errors still complete; regression tests, changelog) | [openminion#405](https://github.com/openminion/openminion/pull/405) | ✅ Approved and merged into `dev` (2026-10-25, all 18 upstream checks passed); shipped in v0.1.12 on PyPI (2026-10-26) and re-verified on the published package |
| Bug: `@tool` arguments typed as a Pydantic model or dataclass reach the function as a plain `dict` (tool crashes, run still reports `completed`) | [openminion#435](https://github.com/openminion/openminion/issues/435) | Reported 2026-10-26 on 0.1.12 and `dev`; fixed by #436, shipped in v0.1.14 and v0.1.15. 2026-10-29: verified on published `openminion==0.1.15` in clean venvs with Pydantic 2.14.1 and 2.10.6, 8/8 checks pass ([`verify/verify_435.py`](verify/verify_435.py)); the same harness fails 8/8 on 0.1.12 |
| Fix PR for #435 (pass validated model and dataclass instances through the `@tool` handler and argument repair; regression tests, changelog) | [openminion#436](https://github.com/openminion/openminion/pull/436) | ✅ Merged into `dev` 2026-10-28 (`988ac4ec`), released in v0.1.14 and v0.1.15. Earlier: 2026-10-27: merged latest `dev` (incl. #432), changelog kept under Unreleased, Pydantic floor unchanged; the pre-existing SDK `Agent.run` alias bug is filed separately as [openminion#454](https://github.com/openminion/openminion/issues/454) and the strict xfail in #436 now links to it (round 3 pushed as `4adb6dc3`, all 18 CI checks green; reply and PR description handed to the account to paste because the app cannot comment upstream) |
| Bug: aliased `@tool` arguments (top-level or nested) rejected through SDK `Agent.run` by the shared runtime (pre-existing on `dev`, split out of #436) | [openminion#454](https://github.com/openminion/openminion/issues/454) | Filed 2026-10-27; confirmed by a maintainer 2026-10-28 (shared argument-mapping defect, not fixed by #436) |
| Fix for #454 (sanitizing and adapter validation both dump by alias, so schema, filter and validation agree on argument keys; alias→field-name repair only for models that accept field names; no model-config changes, Pydantic floor unchanged; #436's strict xfail turned into a passing regression plus top-level, non-alias and invalid-input `Agent.run` tests) | [`Afar88:fix/sdk-alias-args`](https://github.com/openminion/openminion/compare/dev...Afar88:openminion:fix/sdk-alias-args) | 🚧 In progress: branch pushed 2026-10-29 (`010c0dc0`), passes on Pydantic 2.14.2 and 2.10.6; upstream PR not yet opened |

Repro scripts for each are in [`repro/`](repro/) and need no API key. Installed-package
verification harnesses for #435 and #384 (self-contained, asserting, nonzero exit on failure)
and their recorded outputs are in [`verify/`](verify/).
All findings, including rough edges and docs gaps, are in
[WHAT_WE_LEARNED.md](WHAT_WE_LEARNED.md) and [BUILDING_BLOCKS.md](BUILDING_BLOCKS.md).

## Provenance

`airdrop_scout/binance_feed.py` reuses the Binance catalog fetch logic (`CATALOGS`, the
`bapi/apex/.../article/list/query` endpoint, fetch-with-retry and the FREE/CHEAP/PAID keyword
classifier) from the author's earlier MIT-licensed project **Airdrop Radar** (`radar.py`,
github.com/Afar88/airdrop-radar). The article-detail fetch, body flattening, tools, agent and
everything else are new in this repo. OpenMinion is Apache-2.0 and is used as a dependency.

## License

MIT, see [LICENSE](LICENSE).
