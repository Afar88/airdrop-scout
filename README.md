# Airdrop Scout 🛰️

## For the judges

**What it is:** Airdrop Scout is an **OpenMinion** agent that reads new exchange campaign
announcements every day (Binance, OKX, Bitget and KuCoin) and tells its user which ones are
worth doing: **free or under $1, no trading volume**, and, if you set a country, **open to that
country** (`SCOUT_COUNTRY`, default global; see [Country rule](#country-rule)). A second OpenMinion agent
(a verifier subagent) re-reads every pick and can confirm or downgrade it. The result is a short
daily brief with steps, reward, deadline in **WAT** and red flags. It runs every day on GitHub
Actions and can post the brief to Telegram.

**Built for:** Cortensor Hackathon #5 (OpenMinion track). Runs on OpenRouter, OpenAI,
Ollama or NEAR AI Cloud, picked by environment variables; Cortensor Portal is wired too (whole agent or
verifier only, with a "lite" verifier sized for its gateway). **On 2026-12-06 two Portal checks
passed validation** (oss-20b, 46 s and 65 s, both correct downgrades): see [Cortensor Portal](#cortensor-portal).

**Demo video (74 s):** https://youtu.be/MSqWsr4ntFE

![The three rules every campaign is judged against](docs/rules.png)

> Read-only. It never signs in, touches a wallet, or places a trade. Not financial advice.

### How to test in 2 minutes

You need Python 3.11+ and git. Copy and paste:

```bash
# 1. Get the code and install (openminion==0.1.22, pydantic, pytest)
git clone https://github.com/Afar88/airdrop-scout && cd airdrop-scout
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

# 2. No key needed: live exchange feeds, no model (about 10 s)
python -m airdrop_scout --dry-run --days 3 --no-mark-seen

# 3. Offline tests: a real OpenMinion Agent + verifier subagent against a local mock server
pytest

# 4. The full agent with a FREE OpenRouter key (https://openrouter.ai/keys) and a free model
export SCOUT_PROVIDER=openrouter OPENROUTER_API_KEY=sk-or-...
export SCOUT_MODEL=google/gemma-4-31b-it:free
export NEAR_AI_API_KEY=...          # strongly recommended: the free Gemma pool often answers 429
python -m airdrop_scout --days 3 --no-mark-seen

# 5. Optional: one real Cortensor Portal verifier check, with the exact settings that passed
#    2 of 2 on 2026-12-06 (these are also the defaults now). About 1 minute.
export CORTENSOR_API_KEY=...
SCOUT_LITE_TRANSPORT=direct SCOUT_LITE_EXCERPT_CHARS=600 SCOUT_LITE_MAX_TOKENS=3000 \
SCOUT_LITE_TIMEOUT=118 SCOUT_LITE_REASONING=low \
python scripts/verify_saved.py runs/2026-12-01-portal-report.json --provider cortensor-portal --model oss-20b
```

> **Free model warning (step 4).** `google/gemma-4-31b-it:free` shares one upstream pool and
> often answers **HTTP 429**: it did on all 5 daily runs from 2026-12-02 to 12-06, and every one of
> those briefs came from the NEAR AI fallback. With only an OpenRouter key, a 429 ends the run with
> `[scout] provider failure ... 429` and **exit 2** (no brief written). Add `NEAR_AI_API_KEY`
> (https://cloud.near.ai) so the run retries once on NEAR AI, or use a small paid model
> (`SCOUT_MODEL=openai/gpt-4.1-mini`, a few cents per run).

Step 2 prints a brief and a line like
`[dry-run] listed=13 per_exchange={"binance": 9, "okx": 0, "bitget": 3, "kucoin": 1}`.
Step 3 ends with `154 passed, 2 deselected` (the 2 deselected tests hit the live Binance API:
`pytest -m live`). Step 4 takes 2 to 4 minutes and writes `briefs/<date>.md` (on a free-model 429 it says `retrying scout + verifier once on near-ai:...` when `NEAR_AI_API_KEY` is set). Step 5 prints `[verify] <code> MAYBE -> ... (confirmed|downgraded, lite, ~50s)`; a Portal timeout shows as `unverified ... client timeout after 118 s` (exit 2). If every exchange feed is unreachable, any mode exits `7` and the brief says "No sources could be read today" instead of "Nothing new today". The daily GitHub Actions brief usually lands hours after its cron time (see [What to look at](#what-to-look-at)).

**What to expect (real brief, 2026-12-01, trimmed; made before the country setting existed, when the rule was fixed to
Nigeria, so the pick shows a `Nigeria:` line; the default global run shows `Region:` instead):**

```markdown
## 🟢 DO IT — [Word of the Day: Test Your Knowledge on "Trust in Binance AI" to Unlock BNB Rewards!](https://www.binance.com/en/support/announcement/detail/06c340f8882b42738a57dee5708be286)
- **Deadline:** 2026-12-07 00:59 WAT
- **Cost:** free · **Trading volume:** no · **Nigeria:** available
- **Reward:** Share of 14 BNB rewards pool (4 BNB guaranteed on 5 correct answers, ...)
- **Do this:**
  1. Play the Word of the Day quiz
  2. Answer at least five questions correctly
- **Red flags:** KYC required; Tiny cap of 0.01 BNB per user for top reward

## Skipped
- [Team Up, Go Solo or Go Live — Split Up to $2,400,000 in USDC and BNB Token Vouchers!](...) — Requires significant trading volume, unsuitable for no-trading user.
```

In a later run the verifier re-read that same quiz and **downgraded it to MAYBE**: part of the
reward needs trading volume. That line reads
`**Verifier:** ⬇️ downgraded from DO IT by near-ai:openai/gpt-4.1-mini — ...`
([`runs/2026-12-01-near-fallback-brief.md`](runs/2026-12-01-near-fallback-brief.md)).

### What to look at

1. **Newest brief:** [`briefs/LATEST.md`](briefs/LATEST.md) (dated copies in [`briefs/`](briefs/)). The daily job overwrites it
   on each daily run; the 2026-12-01 copy came from a local real-model run. (GitHub skipped the first scheduled try on 2026-12-02, so the schedule now has three tries a day.)
2. **The daily job:** the [Actions tab → daily-scout](https://github.com/Afar88/airdrop-scout/actions/workflows/daily-scout.yml), once a day: three scheduled tries at 10:17, 12:47 and 15:23 UTC (11:17, 13:47, 16:23 WAT), where a try skips itself once a real agent brief (an `[agent]` commit) has landed that day, because GitHub can delay or drop scheduled runs. **In practice scheduled runs start hours late** (7–16 h after the cron time in the week to 2026-12-06, e.g. around 18:43–22:25 UTC), so today's brief often appears in the evening WAT, or the next morning. Plus a "Run workflow" button.
3. **Real run logs:** [`runs/`](runs/), for example the NEAR fallback run with a real verifier verdict: [`runs/2026-12-01-near-fallback.log`](runs/2026-12-01-near-fallback.log).
4. **Building Blocks Tested** (what we used, what worked, what didn't): [BUILDING_BLOCKS.md](BUILDING_BLOCKS.md).
5. **What We Learned** (bugs, rough edges and actionable OpenMinion / Portal feedback, each with a no-key repro): [WHAT_WE_LEARNED.md](WHAT_WE_LEARNED.md).

## Why I built it

I live in Nigeria. Exchanges post many "airdrop" and campaign announcements each week. Most of
them need trading volume, a deposit, or are closed to some countries. The few that are free (a quiz, a
post, a check-in) are buried in long terms and conditions. Reading every one by hand takes time,
and missing the region line can cost money. Airdrop Scout reads them for me, keeps only the free
or under-$1 ones with no trading, and gives me the steps and the deadline in my own time zone.
It is global by default, so anyone can use it; the region check I need is one setting
(`SCOUT_COUNTRY=Nigeria`, see [Country rule](#country-rule)).

## How to use it

1. Install it (step 1 above).
2. Pick a provider and set its key:

   | `SCOUT_PROVIDER` | Model (default) | Endpoint | Key env |
   | --- | --- | --- | --- |
   | `cortensor-portal` | `oss-20b` | `https://api.cortensor.app/v1` | `CORTENSOR_API_KEY` |
   | `openrouter` | `openai/gpt-4.1-mini` (set `SCOUT_MODEL=google/gemma-4-31b-it:free` for free) | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
   | `openai` | `gpt-4.1-mini` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
   | `ollama` | `llama3.1` | `http://127.0.0.1:11434` | none |
   | `near-ai` (also the backup) | `openai/gpt-4.1-mini` | `https://cloud-api.near.ai/v1` | `NEAR_AI_API_KEY` |

   You can also put the variables in `.env` (copy `.env.example`). Real environment variables win.
3. Run `python -m airdrop_scout --days 2`. Without `--no-mark-seen`, campaigns are saved in
   `seen.json`, so tomorrow's brief only shows new ones.

Useful options: `--days N` (look-back window), `--dry-run` (no model), `--no-verify`,
`--max-verify N` (default 5), `--max-details N` (announcements the agent may open, default 8),
`--timeout S`, `--verify-timeout S`, `--session ID`, `--out DIR`, `--country NAME`.
Environment: `SCOUT_COUNTRY` (default empty = global), `SCOUT_VERIFIER_PROVIDER` / `SCOUT_VERIFIER_MODEL`
(run the verifier on another provider, e.g. `cortensor-portal`), `SCOUT_EXCHANGES` (default `binance,okx,bitget,kucoin`), `SCOUT_MODEL`, `NEAR_AI_MODEL`,
`SCOUT_FALLBACK=0` (turn the backup off), `SCOUT_MAX_TOTAL_TOKENS` (default 300000), `OKX_HOST`.

Output files:

| File | What it is |
| --- | --- |
| `briefs/YYYY-MM-DD.md`, `briefs/LATEST.md` | The daily brief (DO IT / MAYBE first, then skipped) |
| `briefs/YYYY-MM-DD.json` | The validated `ScoutReport`, plus `provider` and `provider_attempts` |
| `briefs/YYYY-MM-DD-verify.json` | One record per verified campaign: original and final verdict, reason, checks, provider |
| `briefs/dry-run-YYYY-MM-DD.md` / `.json` | The no-model brief |
| `seen.json` | Campaigns already briefed |

A reply that wraps the report in a label, code fence or prose, or has raw line breaks or a trailing comma in it (NEAR AI answered `scout: {...}` on 2026-12-08), is recovered and validated as a normal report before exit `4` is used; the run's metadata says `salvaged_json`.

Exit codes: `0` ok · `1` no key · `2` provider error · `3` timeout · `4` bad JSON · `6` token budget ·
`7` feed outage: no exchange feed could be read. On `7` the brief is still written, its headline
says "No sources could be read today (N errors)" instead of "Nothing new today", every feed error is
listed, and the JSON has `"feed_outage": true` (plus `feed_errors`, `feeds_checked`, `feeds_failed`).
A partial outage (one exchange down) exits `0` but the brief names the exchange it could not read.

### Daily run on GitHub Actions

[`.github/workflows/daily-scout.yml`](.github/workflows/daily-scout.yml) runs
[`scripts/daily_run.sh`](scripts/daily_run.sh) every day and commits the brief to `main`.
Add these repository secrets (Settings → Secrets and variables → Actions). All are optional:

| Secret | What it turns on |
| --- | --- |
| `OPENROUTER_API_KEY` | The full agent (scout + verifier). Default model `google/gemma-4-31b-it:free`; repo variable `SCOUT_MODEL` changes it. Without it the job runs the tools-only brief and says so. |
| `NEAR_AI_API_KEY` | Backup: if OpenRouter answers 402, 429 or another provider error, the run retries once on NEAR AI Cloud. With only this key, NEAR AI is the main provider. |
| `CORTENSOR_API_KEY` | Opt-in, with the repo **variable** `SCOUT_VERIFIER_PROVIDER=cortensor-portal`: the verifier runs on Cortensor Portal in lite mode (at most 2 checks). On 2026-12-06 the lite direct path with low reasoning passed 2 of 2 checks ([Cortensor Portal](#cortensor-portal)). |
| `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` | After the commit, [`scripts/send_telegram.py`](scripts/send_telegram.py) posts a short summary: count per exchange, each DO IT (name, what to do, reward, deadline in WAT, link), skipped count, and the mode. A Telegram error never fails the job. |

The country rule comes from the repository **variable** `SCOUT_COUNTRY` (not a secret); leave
it unset for global, or set it to `Nigeria` to skip campaigns that exclude Nigeria.

If the model run still fails, the job falls back to the tools-only brief (also written to
`briefs/LATEST.md`), so every day has a brief. That fallback is committed as
`[tools-only-fallback]` and a total feed outage (exit 7) as `[feeds-outage]`; neither counts as the
day's run, so the next scheduled try still runs and can replace it with a real `[agent]` brief.
The workflow never creates or prints secrets. A separate [`tests`](.github/workflows/tests.yml)
workflow runs the offline test suite and pyflakes on every push and pull request (no secrets).

### Country rule

By default the scout is **global**: it has no country rule, so a region limit is listed under
red flags but never makes a campaign SKIP on its own. Set one country to filter on it:

```bash
export SCOUT_COUNTRY=Nigeria                    # or: python -m airdrop_scout --country Nigeria
```

With a country set, a campaign is SKIP **only** when it excludes that country (or a group that
clearly contains it). The scout prompt, the verifier's `region` check, the tools-only heuristics
(`eligibility_lines` also picks up lines naming the country) and the brief all follow the same
setting; the brief header says `country rule: global` or `country rule: Nigeria`, and each pick
shows `**Region:**` (global) or `**Nigeria:**`. The JSON field is `region`; older briefs with a
`nigeria` field still load. Deadlines are still shown in WAT.

### Cortensor Portal

The hosted Portal (`https://api.cortensor.app/v1`, OpenAI-compatible, Bearer key, models
`gemma4`, `oss-20b`, `qwen`; `oss-120b` disabled; free plan 100 requests / 2 h) is wired two ways:
the whole agent (`SCOUT_PROVIDER=cortensor-portal`), or only the verifier subagent
(`SCOUT_VERIFIER_PROVIDER=cortensor-portal`, model `SCOUT_VERIFIER_MODEL`, default `oss-20b`) while
the scout runs on OpenRouter or NEAR AI. `scripts/verify_saved.py` re-runs only the verifier on a
saved brief, to test a provider without a new scout turn.

**Lite verifier (default on Portal).** `SCOUT_VERIFIER_MODE=lite` (auto when the verifier's
provider is `cortensor-portal`; `full` forces the tool-using verifier) makes each check one short
model turn instead of a tool loop:

1. Python fetches the announcement and keeps only the title, opening line, `(UTC)` times,
   eligibility lines and lines about rewards, rules, costs, deposits, trading, KYC and regions,
   capped at `SCOUT_LITE_EXCERPT_CHARS` (default 600).
2. The model gets a short prompt with that excerpt and no tools, and answers with one small JSON
   object (confirm or downgrade only; Python still blocks upgrades and checks the deadline).
3. Each request has a client timeout under the gateway limit (`SCOUT_LITE_TIMEOUT`, default 118 s)
   and `max_tokens` (`SCOUT_LITE_MAX_TOKENS`, default 3,000).

**Transport.** `SCOUT_LITE_TRANSPORT=direct` (the default since 2026-12-07) sends that prompt as one
plain OpenAI-compatible request with no OpenMinion runtime, with low reasoning effort
(`SCOUT_LITE_REASONING=low`: `Reasoning: low` in the system prompt plus `reasoning_effort`;
`medium`/`high` raise it, `off` sends neither). It doesn't count as SDK use; the record says so in
its notes. `SCOUT_LITE_TRANSPORT=sdk` runs the same check as
`openminion.subagent(..., tools=[], output_type=Verification)` on its own runtime; on real Portal
that path has not passed yet (client timeouts on 2026-12-01). These defaults (oss-20b, direct, 600,
3,000, 118 s, low) are exactly the settings that passed below.

```bash
python scripts/verify_saved.py runs/2026-12-01-portal-report.json                     # defaults: oss-20b, lite, direct
python scripts/verify_saved.py runs/2026-12-01-portal-report.json --transport sdk     # lite through openminion.subagent
```

**Passing Portal checks (real runs, 2026-12-06,
[`portal-rerun.log`](runs/2026-12-06-portal-rerun.log)).** oss-20b, lite, direct, 600-char
excerpt, max_tokens 3,000, 118 s timeout, `SCOUT_LITE_REASONING=low`:

| Run | Campaign | Result |
| --- | --- | --- |
| [a4](runs/2026-12-06-portal-a4-verify.json) | Binance December Referral Tournament (MAYBE) | **Validated in 46.4 s:** downgraded to SKIP, "Requires trading volume, not free" |
| [a5](runs/2026-12-06-portal-a5-verify.json) | Hold USD1 to Share 5 Million USD1 Tokens (MAYBE) | **Validated in 64.8 s:** downgraded to SKIP, "Deadline passed" (2026-12-04) |

The same setup without low reasoning timed out 3 of 3 times at 118 s that day (a1 to a3 in the
same log). Reasoning length decides whether Portal's oss-20b fits under the ~124 s gateway limit.
Some per-check notes are thin (e.g. `kyc ok=True` with note "KYC required"); the verdict and
reason are right, and Python still blocks any upgrade.

**Earlier attempts (real runs, 2026-12-01), before the fixes above: none passed validation.**

| Run | Model | Mode | Result |
| --- | --- | --- | --- |
| [`portal.log`](runs/2026-12-01-portal.log) #1 | gemma4 | full (tools) | HTTP 504 after about 130 s |
| #2 | gemma4 | full | HTTP 502 "Model returned a function that was not advertised" (78 s) |
| #3 | oss-20b | full | HTTP 504 after 124 s |
| [`portal-lite.log`](runs/2026-12-01-portal-lite.log) #1 | oss-20b | lite, SDK | client timeout at 110 s (first request) |
| #2 | qwen | lite, SDK | client timeout at 110 s (first request) |
| #3 | oss-20b | lite, direct (3.4k-char prompt) | client timeout at 110 s |
| #4 | oss-20b | lite, direct (1.9k-char prompt, max_tokens 1,000, 118 s) | **HTTP 200 in 103.5 s**, but the reply was empty |
| #5 | oss-20b | lite, direct (600-char excerpt, max_tokens 3,000, 118 s) | **HTTP 200 in 97.2 s, `finish_reason=stop`, 778 completion tokens: a real answer** (downgrade MAYBE → SKIP, "referral trading/deposit required"). It failed validation: the model copied the prompt placeholder `cost\|trading_volume\|...` into a check's `aspect`. Fixed after the run (prompt + tolerant `aspect`); not re-run |
| #6 | gemma4 | lite, SDK (same limits, with the fix) | client timeout (127 s turn) |
| sanity | oss-20b | one plain request, "Reply with the word OK", max_tokens 20 | **HTTP 200 in 30.7 s**, `finish_reason=length`: all 20 tokens went to `reasoning`, so `content` was empty |

So Portal works and a small enough request comes back inside the ~124 s gateway limit. Run #5
shows oss-20b can do the check when it gets room to reason (778 tokens) and a 600-character
excerpt; #4 and the sanity call show a low `max_tokens` is spent on reasoning and leaves
`content` empty. Through OpenMinion even the tool-less turn didn't finish, because the SDK adds about 7.9 KB of system context and a second "freshness" classifier
call to every turn ([WHAT_WE_LEARNED.md §20](WHAT_WE_LEARNED.md)). Every failure left the pick
`unverified` with its original verdict, and the brief still came out. Portal stays opt-in for the
daily job; the passing runs above are the 2026-12-06 fix.

## How it works

```
 exchange feeds (public, no keys)          OpenMinion 0.1.22
 Binance · OKX · Bitget · KuCoin           ┌──────────────────────────────────────┐
        │                                  │ Agent "scout"                         │
        ▼                                  │  tools: list_recent_campaigns,        │
 @tool list_recent_campaigns ◄─────────────│         fetch_campaign_details,       │
 @tool fetch_campaign_details ◄────────────│         check_seen                    │
        │                                  │  output_type=ScoutReport (typed JSON) │
        │                                  └───────────────┬──────────────────────┘
        │                                                  │ DO_IT / MAYBE
        │                                  ┌───────────────▼──────────────────────┐
        └─────────────────────────────────►│ openminion.subagent "verifier"       │
                                           │  one per pick, own session,           │
                                           │  only fetch_campaign_details,         │
                                           │  output_type=Verification             │
                                           └───────────────┬──────────────────────┘
                                                           ▼
             Python: confirm or downgrade only, deadline check, UTC → WAT
                                                           ▼
             briefs/<date>.md + .json → git commit (Actions) → Telegram
```

1. **Scout agent.** `list_recent_campaigns` is forced as the first step. The agent opens the
   announcements that could fit and reads the text chunks, the eligibility lines (regions, KYC,
   minimums, holding, volume) and every `(UTC)` / `(UTC+8)` time already converted to WAT. It
   returns a `ScoutReport` that OpenMinion validates.
2. **Verifier subagent.** For each DO IT and MAYBE, `openminion.subagent(...)` makes a second
   agent on the same runtime with only `fetch_campaign_details`. It re-reads the announcement
   and returns a typed `Verification`. On Cortensor Portal it runs in lite mode instead: Python
   pre-fetches a trimmed excerpt and the subagent gets no tools (see [Cortensor Portal](#cortensor-portal)). Python only lets it confirm or downgrade, and downgrades to
   SKIP itself when the deadline has passed.
3. **Exchanges.** Binance (CMS article API), Bitget (`api.bitget.com` announcements API + its
   article pages), OKX (`/api/v5/support/announcements` + its help pages) and KuCoin
   (`api.kucoin.com/api/v3/announcements?annType=activities` + its announcement pages). All are
   public, no-key endpoints; a feed that errors is skipped with a warning, the rest still run.
   Codes are the Binance 32-hex code, `okx:<slug>`, `bitget:<id>` or `kucoin:<annId>`; they are
   also the `seen.json` keys.
   **Bybit is not included:** its API answers HTTP 403 (geo-blocked by CloudFront) to the
   sandbox and to US-hosted GitHub runners. **OKX** serves its US site to US IPs, which has no
   global "Latest events", so it often finds 0; the brief shows a warning. Details:
   [WHAT_WE_LEARNED.md §16](WHAT_WE_LEARNED.md).
4. **NEAR AI backup.** NEAR AI Cloud is OpenAI-compatible, so it is the same OpenMinion `openai`
   provider block with another `base_url` and key env. A `ProviderError` on the scout turn retries
   scout + verifier once on NEAR AI. If only some verifier calls fail, only those are re-checked.
   The brief and JSON say which provider answered.
5. **Daily job + Telegram.** See [Daily run on GitHub Actions](#daily-run-on-github-actions).

OpenMinion SDK pieces used (package root only, no internal imports):

| Need | OpenMinion API | Where |
| --- | --- | --- |
| Python tools the model can call | `@tool(min_scope="READ_ONLY", idempotent=True)` | `airdrop_scout/tools.py` |
| Agent with tools | `Agent(tools=[...], forced_tools=["list_recent_campaigns"], instructions=...)` | `airdrop_scout/agent.py` |
| Typed output | `Agent(output_type=ScoutReport)` → `result.output` | `airdrop_scout/models.py` |
| Second agent | `openminion.subagent(parent, tools=[...], output_type=Verification, timeout_seconds=...)` | `airdrop_scout/verifier.py` |
| Sessions, deadlines, clean close | `session_id=...`, `run(..., timeout_seconds=...)`, `with Agent(...) as agent:` | `agent.py` |
| Errors | `ProviderError` (`code`, `details["status_code"]`), `TurnTimeoutError`, `AgentOutputValidationError.raw_text` | `agent.py`, `verifier.py` |
| Token budget | `OPENMINION_BRAIN_MAX_TOTAL_LLM_TOKENS` (raised to 300k) | `agent.py` |
| Provider switching | project-local `agents.json` via `Agent(config_path=..., agent_id="scout")`, `OPENMINION_HOME` | `airdrop_scout/config.py` |

## Hackathon judging map

| Criterion | Where it is proven |
| --- | --- |
| Working functionality (25%) | Real runs in [`runs/`](runs/) (OpenRouter scout, NEAR fallback with a real verifier downgrade, exchange smoke run); daily briefs in [`briefs/`](briefs/); [Actions](https://github.com/Afar88/airdrop-scout/actions/workflows/daily-scout.yml) |
| OpenMinion SDK usage (20%) | [How it works](#how-it-works) table; [`agent.py`](airdrop_scout/agent.py), [`verifier.py`](airdrop_scout/verifier.py), [`tools.py`](airdrop_scout/tools.py), [`config.py`](airdrop_scout/config.py) |
| Reproducibility / demo (20%) | [How to test in 2 minutes](#how-to-test-in-2-minutes); 154 offline tests (also run by the [`tests`](.github/workflows/tests.yml) workflow on every push) incl. a real `Agent` + `subagent` vs [`tests/mock_openai.py`](tests/mock_openai.py); [demo video](https://youtu.be/MSqWsr4ntFE) |
| Building-block findings (25%) | [WHAT_WE_LEARNED.md](WHAT_WE_LEARNED.md) (21 sections plus a top-10 feedback list: bugs, rough edges, 0.1.10 → 0.1.22 changes, Portal runs), [BUILDING_BLOCKS.md](BUILDING_BLOCKS.md), repros in [`repro/`](repro/), harnesses in [`verify/`](verify/), [upstream contributions](#openminion-contributions) |
| Cortensor relevance (10%) | `cortensor-portal` preset (`oss-20b`, `https://api.cortensor.app/v1`) in [`config.py`](airdrop_scout/config.py), mirrored from `openminion setup`; whole agent or verifier only, plus a Portal-sized "lite" verifier. 9 Portal attempts on 2026-12-01 failed; on 2026-12-06 low-reasoning lite checks passed 2 of 2 in 46 to 65 s ([Cortensor Portal](#cortensor-portal)); findings on latency, reasoning tokens and SDK overhead in [WHAT_WE_LEARNED.md §19–20](WHAT_WE_LEARNED.md). |
| Bonus: bug reports + fix PRs | 4 original OpenMinion bugs reported, each confirmed by a maintainer, each with a fix PR: 3 merged (#383, #405, #436), 1 in review (#528). See [OpenMinion contributions](#openminion-contributions). |

## OpenMinion contributions

| What | Link | State |
| --- | --- | --- |
| Bug: `@tool` breaks with `from __future__ import annotations` + `Annotated` | [issue #376](https://github.com/openminion/openminion/issues/376) | Fixed |
| Fix for #376 | [PR #383](https://github.com/openminion/openminion/pull/383) | ✅ Merged |
| Bug: `Agent.run` says `completed` after an internal runtime error | [issue #384](https://github.com/openminion/openminion/issues/384) | Fixed in v0.1.12 (issue left open for the maintainer's release checks) |
| Fix for #384 | [PR #405](https://github.com/openminion/openminion/pull/405) | ✅ Merged |
| Bug: Pydantic model / dataclass `@tool` arguments arrive as plain dicts | [issue #435](https://github.com/openminion/openminion/issues/435) | Fixed in v0.1.14 |
| Fix for #435 | [PR #436](https://github.com/openminion/openminion/pull/436) | ✅ Merged |
| Bug: aliased `@tool` arguments rejected through SDK `Agent.run` | [issue #454](https://github.com/openminion/openminion/issues/454) | Confirmed by a maintainer |
| Fix for #454 | [PR #528](https://github.com/openminion/openminion/pull/528) | 🟡 Open, in maintainer review |

PR #528: All 38 commits are mine; the maintainer confirmed ["Your branch and credit remain yours"](https://github.com/openminion/openminion/pull/528#issuecomment-6982852092).
The maintainer independently verified it at `8bef5da3` (93 focused tests, 561 critical-path tests passed)
([review comment](https://github.com/openminion/openminion/pull/528#issuecomment-7189299108)).

Repro scripts (no API key) are in [`repro/`](repro/). Installed-package checks for #384 and #435
are in [`verify/`](verify/).

## Links

- Demo video: https://youtu.be/MSqWsr4ntFE
- DoraHacks BUIDL: https://dorahacks.io/buidl/50259
- [BUILDING_BLOCKS.md](BUILDING_BLOCKS.md): how the pieces fit and which OpenMinion feature each uses
- [WHAT_WE_LEARNED.md](WHAT_WE_LEARNED.md): every finding, with dates and logs

## Project layout

```
airdrop_scout/
  __main__.py      CLI (python -m airdrop_scout)
  agent.py         scout Agent run + NEAR AI fallback
  verifier.py      verifier subagent, confirm-or-downgrade rules
  tools.py         the @tool functions the model calls
  feeds.py         exchange router (SCOUT_EXCHANGES)
  binance_feed.py  okx_feed.py  bitget_feed.py  kucoin_feed.py  html_text.py
  models.py        ScoutReport, CampaignVerdict, Verification (Pydantic)
  config.py        provider presets → project-local agents.json
  brief.py         markdown brief (UTC → WAT in Python)
  dryrun.py        no-model heuristics
  memory.py        seen.json store
  region.py        country rule (SCOUT_COUNTRY, default global)
  timeutil.py      UTC / UTC+8 → WAT
scripts/daily_run.sh       the daily job
scripts/send_telegram.py   Telegram summary (stdlib only)
scripts/verify_saved.py    re-run only the verifier on a saved brief (provider tests)
.github/workflows/         daily-scout.yml
tests/                     offline tests + saved exchange responses + mock OpenAI server
briefs/  runs/             daily briefs, real run logs
repro/  verify/            upstream bug repros and verification harnesses
```

## Tests

```bash
pytest            # 154 offline tests, no key, no network
pytest -m live     # 2 tests against the real Binance API
```

The offline suite runs the real `openminion.Agent` and `openminion.subagent` (no mocks inside
OpenMinion) against [`tests/mock_openai.py`](tests/mock_openai.py), a scripted
`/v1/chat/completions` server. It covers the tool loop, typed output, each error type, the
verifier (confirm, downgrade, attempted upgrade, bad JSON), the NEAR fallback (mocked 402 and
429, NEAR also failing, verifier-only 402, no NEAR key), the OKX, Bitget and KuCoin feeds from saved
responses, the daily script paths and the Telegram summary (with a mocked `urlopen`). The mock
server is not a model, so it says nothing about how well a model judges campaigns; the real runs
in [`runs/`](runs/) do.

## Safety

- **No keys in the repo.** Keys come from environment variables or GitHub secrets. Generated
  `agents.json` files only hold the variable names (`api_key_env`), never the values.
- **Read-only tools.** The three tools the model can call only read public announcement pages
  and the local `seen.json`. They are declared `READ_ONLY` to OpenMinion.
- **Never trades.** There is no exchange login, no wallet, and no order code anywhere.
- **The model can't upgrade a verdict.** Python enforces confirm-or-downgrade and the deadline check.
- Not financial advice. Always read the official announcement before joining a campaign.

## Provenance

`airdrop_scout/binance_feed.py` reuses the Binance catalog fetch logic (`CATALOGS`, the list
endpoint, fetch-with-retry and the FREE/CHEAP/PAID keyword classifier) from the author's earlier
MIT-licensed project **Airdrop Radar** (github.com/Afar88/airdrop-radar). Everything else is new
in this repo. OpenMinion is Apache-2.0 and is used as a dependency.

## License

MIT, see [LICENSE](LICENSE).
