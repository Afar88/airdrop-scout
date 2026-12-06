# What we learned

Notes from building Airdrop Scout on **openminion 0.1.10** (PyPI latest when we
started, 2026-10-23), Python 3.12.15, Linux aarch64. Each item says what we saw,
how to reproduce it, and what we did about it. Items marked **[bug]** are
candidates for an upstream issue and fix PR. Repro scripts are in `repro/` and
need **no API key**: they use the keyless `echo` provider or the scripted local
OpenAI-compatible server in `tests/mock_openai.py`.

**2026-12-01:** upgraded to **openminion 0.1.22**. What changed and what broke is in
§12; items 4, 5 and 7 were re-checked on 0.1.22 and still hold.

## Top 10 actionable feedback (short version)

1. **Bugs we reported and fixed:** `@tool` + postponed annotations (§1, #376 → PR #383, merged),
   `run_state="completed"` after a runtime error (§2, #384 → PR #405, in 0.1.12), model/dataclass
   tool args as dicts (§10a, #435 → PR #436, in 0.1.14), aliased tool args via `Agent.run`
   (#454 → PR #528, in review).
2. **A tool that needs approval should not look like success.** On 0.1.22 a plain `@tool` asks
   for confirmation; with no `approval_callback` the turn returns the prompt as its answer.
   Raise or return a typed "approval required" status, and say in the docs that lookups need
   `min_scope="READ_ONLY"` (§12).
3. **Token budget exhaustion should be typed.** Going over the 100k per-turn budget ends the turn
   with plain text, not an exception (§12).
4. **Send the `output_type` schema** (or use provider `response_format`), and drop the "Never
   expose raw JSON" line when a typed output is asked for (§5).
5. **Warn when `instructions` are truncated** (about 650–890 characters kept), or keep them out of
   the identity budget (§4).
6. **Document the tool-result limits** (1,200 chars per string, 16 items) and tell the model when
   it was cut (§6).
7. **Make the documented minimal config work from the SDK** (default `console` channel) and don't
   save a session for a denied turn (§3).
8. **`AgentRunResult.text` should be the raw reply** without the `"<agent>: "` prefix (§7).
9. **Let a typed, tool-less subagent be small:** an option to skip the freshness classifier and
   trim the ~7.9 KB system context; it decides whether a turn fits a slow gateway (§20).
10. **Portal:** document the ~124 s gateway cut-off and that `oss-20b` / `gemma4` spend
    `max_tokens` on a separate `reasoning` field first (an empty `content` with
    `finish_reason=length`); even a tiny prompt took about 30 s (§19–20).

---

## 1. `@tool` breaks with `from __future__ import annotations` + `Annotated` [bug, fixed upstream PR]

**Upstream:** reported as [openminion#376](https://github.com/openminion/openminion/issues/376) (a maintainer confirmed it in scope), fixed in [openminion#383](https://github.com/openminion/openminion/pull/383). Per the maintainer's review, the fix uses no blanket fallback. An unresolvable name raises a clear `TypeError`.

**Seen:** `openminion/tools/decorator.py::_build_args_model` passes the raw
`inspect.signature` annotations to `pydantic.create_model`. Under PEP 563 these
are strings, so `Annotated[int, Field(description=...)]` (or any name that is not
a builtin) can't be resolved and the args model stays "not fully defined".
Plain `int`/`str` still work, which is why the docs examples don't hit it.

**Repro:** `python repro/repro_tool_future_annotations.py`
```
plain: schema OK
annotated: schema FAILED -> PydanticUserError: `annotatedArgs` is not fully defined ...
run_state: completed | text: a: State machine error: class-not-fully-defined: `annotatedArgs` is not fully defined ...
after fix: {'default': 2, 'description': 'Look-back days', 'title': 'Days', 'type': 'integer'}
```
**Proposed fix (small PR):** in `_build_args_model`, resolve annotations with
`typing.get_type_hints(func, include_extras=True)` and fall back to the raw
annotation only if that fails. The repro script patches this in and shows the
schema comes out right, parameter descriptions included. Add a unit test that
decorates a function defined in a module using `from __future__ import annotations`.

**Workaround here:** `airdrop_scout/tools.py` doesn't use the future import.

## 2. Runtime errors come back as a "completed" reply, not an exception [bug]

**Upstream:** [openminion#384](https://github.com/openminion/openminion/issues/384). There's a standalone trigger with nothing to do with item 1: a tool that returns a non-JSON-serializable object (`repro/repro_run_state_completed_on_error.py`). It reproduces on 0.1.10 and on `dev` 367aa481. Fixed in [openminion#405](https://github.com/openminion/openminion/pull/405), merged into `dev` on 2026-10-25 (commit f9c4f65b) and released in [openminion 0.1.12](https://github.com/openminion/openminion/releases/tag/v0.1.12) on 2026-10-26. Re-checked on the published `openminion==0.1.12` in a fresh venv: the non-serializable tool result now returns `run_state="failed"` with `error_code=RUNTIME_ERROR`, while a recoverable tool failure and a normal tool turn still return `completed`. The persisted `event_run_facts` row matches (`failed`, `has_error=1` for the fatal case). That verification was posted on #384 on 2026-10-27, as the maintainer asked before closing. The maintainer then asked for a self-contained probe that asserts each case and reads the exact run through the public reader, plus the cancellation, timeout and approval-pause checks. `verify/verify_384.py` does that; on published 0.1.15 (2026-10-29) fatal/recoverable/success, timeout (`TurnTimeoutError`, persisted `failed`), `cancel_event` cancellation (persisted `failed`, `error_code=CancelledError`) and approval pause/allow/deny all pass. One finding: cancelling a `submit_turn` handle while it waits for approval never runs the tool and returns an empty result, but the persisted run is sometimes `completed` (the denial reply) instead of `failed`; it reproduces on 0.1.12 too, so it predates #405 (`verify/repro_cancel_during_approval.py`). Also noted: cancelling during a synchronous tool returns at once, but the tool body keeps running to completion in the background.

**Seen:** in item 1 the run doesn't raise. `AgentRunResult.run_state == "completed"`
and `result.text == "a: State machine error: ..."`. Without `output_type` the
caller treats an internal failure as the agent's answer. 0.1.8 fixed the same
pattern for provider failures (`ProviderError`), but internal state-machine
errors still slip through.

**Repro:** same script as item 1 (the `run_state:` line).
**Suggestion:** raise a typed error (or at least set `run_state="failed"` and a
structured error) when the brain hits a state-machine error.

## 3. The documented minimal config fails from the SDK, and the failed session can't be reused [bug + docs]

**Seen:** the "Minimal config" on *Getting Started → Configuration*
(`{"default_agent":"default","agents":{"default":{"name":"default","provider":"echo"}}}`)
fails with `Agent(config_path=...)`:
`RuntimeError: inbound authenticity denied (reason=invalid_channel, mode=warn)`.
The agent has no `default_channel`, so the gateway sees an empty channel.
- It's a bare `RuntimeError`, not a public exception type.
- The message says `mode=warn`, but the turn is still denied.
- The denied turn still saves the session with channel `''`. Reusing that
  `session_id` after fixing the config fails with
  `ValueError: Session 's1' belongs to channel '', not 'console'`.

**Repro:** `python repro/repro_minimal_config_channel.py`
```
1. documented minimal config, session s1: RuntimeError: inbound authenticity denied (reason=invalid_channel, mode=warn)
2. + default_channel=console, fresh session s2: OK -> 'default: hello (thinking=minimal)'
3. + default_channel=console, re-using s1: ValueError: Session 's1' belongs to channel '', not 'console'
```
**Suggestion:** default SDK turns to the `console` channel when the agent has
none (or add `default_channel` to the documented minimal config). Don't save a
session for a turn that was denied before it started.
**Workaround here:** `config.py` always writes `"default_channel": "console"`.

## 4. `Agent(instructions=...)` gets cut to roughly 640–890 characters [rough edge, undocumented]

**Seen:** `instructions` becomes `override_system_prompt` and is rendered in
the `[IDENTITY]` block, which has a token budget. Longer text is cut with
`...[truncated]`: we saw about 890 chars kept in the `reflect` phase and about
660 in `decide`. Nothing in the docs mentions a limit. Our first prompt (task
method plus JSON schema) lost everything after the first few rules.

**Repro:** `python repro/repro_runtime_rough_edges.py` → line `A.`
```
A. instructions sent: 1698 chars; identity block: 667 chars; truncated=True
```
**Workaround here:** `instructions` is a 324-character persona. The full method
and the JSON schema go in the run message, which is sent whole.
**Suggestion:** document the limit, warn when `instructions` gets truncated, or
send caller instructions outside the identity budget.

## 5. `output_type=` only validates; the schema is never sent to the model [docs gap]

**Seen:** `Agent._coerce_output` checks the final text against the Pydantic
model, but the model's JSON schema isn't in any provider request. The runtime's
own `[TOOL RESULT FORMAT]` system block also tells the model *"Never expose raw
JSON"*, which works against asking for a JSON-only answer.

**Repro:** `repro_runtime_rough_edges.py` → line `B.`
```
B. 'answer' schema present in any request: False; 'Never expose raw JSON' present: True
```
**Workaround here:** `models.schema_hint()` puts the compact JSON schema in the run message.
**Suggestion:** inject the schema (or use provider-native `response_format`) when
`output_type` is a Pydantic model, and leave out the "never expose raw JSON"
line in that case.

## 6. Tool results are compacted to 1200 chars per string and 16 items per list or dict [rough edge, undocumented]

**Seen:** `modules/brain/loop/tools/messages.py` compacts tool outputs before the
model sees them (`TOOL_MESSAGE_STRING_LIMIT = 1200`,
`TOOL_MESSAGE_SEQUENCE_LIMIT = 16`, `TOOL_MESSAGE_DEPTH_LIMIT = 8`). A tool that
returns one long string, such as a JSON dump or an announcement, is quietly cut
to its first 1200 characters. Dict returns are also copied into a JSON
`summary` string, which spends tokens on duplicate content.

**Repro:** `repro_runtime_rough_edges.py` → line `C.`
```
C. tool returned 5000 chars; model saw 1214 chars ending 'xx...[truncated]'
```
**Workaround here:** the tools return dicts. Announcement text comes as up to 14
chunks of 1100 characters or less, and campaign lists are paged 15 at a time
(`offset` / `next_offset`). `tests/test_tools.py::test_fetch_output_fits_openminion_compaction_limits` checks this.
**Suggestion:** document the limits on the Tool System page, and either make them
configurable or tell the model the output was truncated in a way it can act on.

## 7. `AgentRunResult.text` starts with `"<agent name>: "` [bug vs docs]

**Seen:** the API reference calls `text` the "raw reply text", but
`services/brain/post_execution/postprocess_response.py` returns
`f"{agent_name}: {response_text}"`. Structured output still validates only
because of the `_extract_json_object` fallback.

**Repro:** `repro_runtime_rough_edges.py` → line `D.`
```
D. result.text = 'a: {"answer": "done"}'  output = Out(answer='done')
```

## 8. `stats` under-reports LLM calls and tokens [bug]

**Seen:** one `Agent.run` makes several provider requests (decide/act, plus
internal `FreshnessContract`, `FinalizationStatus` and `ClosureJudgment`
structured calls, and a memory fact-extraction call when memory is on), but
`result.stats["llm_calls"]` reports `1` and the token counts are short. This
matters for cost on paid providers and for latency on Cortensor Portal.

**Repro:** `repro_runtime_rough_edges.py` → line `E.`
```
E. provider requests = 5; stats.llm_calls = 1; stats.input_tokens = 30 (mock reported 10/request)
```
In our scout run against the mock: 7 provider requests for list → fetch →
answer, with `runtime.memory_enabled=false` (8–9 with memory on).
**Workaround here:** `config.py` sets `runtime.memory_enabled=false`, because the
scout keeps its own `seen.json`. That saves one LLM call per run.

## 9. Docs and package versions don't match

- The docs site (generated 2026-10-19) calls **v0.1.8** "the current public
  preview", and the quickstart pins `openminion==0.1.8`. PyPI ships **0.1.10**.
  We found no 0.1.9/0.1.10 notes on the docs pages we read.
- The quickstart creates the venv with `python3.11`. 3.12.15 worked fine.
- The public API we used (`Agent`, `tool`, `ProviderError`, `TurnTimeoutError`,
  `AgentOutputValidationError`, `APIRuntime`, `openminion.api.*`) matched the
  0.1.8 reference exactly in 0.1.10.
- `dir(openminion)` doesn't list the lazy exports, so they look missing in a
  REPL. `from openminion import Agent` still works.

## 10a. `@tool` model and dataclass arguments arrive as plain dicts [bug, fixed upstream]

A `@tool` parameter typed as a Pydantic model or a dataclass is validated, then dumped back to a
`dict` before the function is called (`tools/decorator.py` `_handler` calls `model_dump()`, and
`modules/tool/runtime/argument_repair.py` does the same). Code like `order.qty` then raises
`AttributeError`, the model only sees a generic tool failure, and the run still ends `completed`.
Reproduces on 0.1.12 and `dev` with no API key: `repro/repro_tool_model_args_arrive_as_dict.py`.

**Upstream:** [openminion#435](https://github.com/openminion/openminion/issues/435), fix in
[openminion#436](https://github.com/openminion/openminion/pull/436) (against `dev`, with
regression tests and an Unreleased changelog entry), merged into `dev` 2026-10-28 and released in
0.1.14/0.1.15. Verified 2026-10-29 on the published `openminion==0.1.15` in clean venvs with
Pydantic 2.14.1 and 2.10.6 (`verify/verify_435.py`, 8/8 pass: BaseModel, standard and Pydantic
dataclasses, nested values, constraints/defaults, invalid and extra input rejection, alias and
canonical handler mappings, and SDK `Agent.run`). The same harness fails all 8 checks on 0.1.12.
Aliased `@tool` arguments (top-level or nested) still fail through SDK `Agent.run` on `dev` because of a separate shared-runtime bug (canonical `model_dump()` and then alias-only re-validation). That bug is filed as [openminion#454](https://github.com/openminion/openminion/issues/454) (2026-10-27); #436 keeps it as a strict xfail whose reason links to #454.

## 10. Other observations

- **`forced_tools`:** on the first step only the forced tool is shown to the model,
  with `tool_choice: "auto"` (not `"required"`). Later steps show all tools.
- **Runtime construction needs the key:** `APIRuntime.from_config_path` raises
  `ProviderError("... API key is missing")` when the key env var is empty, so you
  can't even build a runtime to inspect without one. Tests set placeholder keys.
- **Log flood:** `Agent` builds its runtime with `logging_mode="interactive"`, and
  every run prints 100+ INFO lines (`registered via REGISTRAR ...`) to stderr.
  Setting `runtime.log_level: "WARNING"` in the config fixes it, so `config.py`
  does that (`SCOUT_LOG_LEVEL` to change it).
- **URL-grounding guard (good):** if the final answer cites a URL that isn't in
  any tool result, the runtime asks the model again ("Your previous reply cited
  source URLs that do not appear in the successful tool results ..."). That's why
  our tools include `url` in every campaign.
- **Cortensor Portal preset:** `openminion setup --provider cortensor-portal`
  maps Portal onto the `openai` adapter (base URL `https://api.cortensor.app/v1`,
  `CORTENSOR_API_KEY`, 480 s request timeout). `config show` therefore lists the
  provider as `openai`. Expect that when reading configs.
- **Proxies:** httpx follows `HTTP(S)_PROXY` even for `127.0.0.1`. Local Ollama or
  mock endpoints behind a proxy need `NO_PROXY=127.0.0.1,localhost`.
- **Real endpoints confirmed without a key:** with placeholder keys, both
  Cortensor Portal and OpenRouter returned a typed
  `ProviderError(code="AUTH_ERROR")` with `details.status_code == 401` and the
  upstream message, so the config and adapter wiring reach the real APIs.

## 11. First real-model run: Gemma 4 31B (free) on OpenRouter

Date 2026-10-24, `google/gemma-4-31b-it:free`, `--days 2`, openminion 0.1.10.

- **Free-tier 429s are upstream and bursty.** On the evening of 2026-10-23, both
  Gemma 4 free models (31B and 26B-A4B) returned `429 Provider returned error`.
  On the morning of 2026-10-24, one attempt hung for more than 115 s before we
  killed it. The next attempt failed after about 25 s with the same 429. The
  attempt after that, a minute later, succeeded. The 429s did **not** count
  toward the key's `free_model_daily_requests` (still 0/50 after them, per
  `GET /api/v1/key`). OpenMinion returns them as a typed
  `ProviderError(code="RATE_LIMITED", details.status_code=429,
  reason_code="provider_rate_limited")`, which made them easy to tell apart.
  Practical rule: retry a 429 after a short pause before you switch models.
- **Request cost:** the successful run used **2** free requests on
  OpenRouter's counter. That is the forced `list_recent_campaigns` call and
  then the final answer. Per item 8, `stats.llm_calls` reported 1. The
  closure/finalization structured calls we saw against the mock did not add to
  the OpenRouter count here. The 50 free requests a day are enough for many
  runs.
- **Latency:** about 29 s inside `Agent.run` (`duration_ms=29262`), about 35 s
  wall clock with startup. Tokens: 8,640 input, 612 output.
- **Tool calling:** Gemma called the forced tool correctly. Then it chose not to
  call `fetch_campaign_details`, because both campaigns had "Trade ..." titles.
  The method allows that ("titles that obviously require trading can be marked
  SKIP without fetching"). So `nigeria` (now the `region` field, global by default) stayed `"unclear"` and `deadline_utc`
  stayed `""` instead of being made up, which is the right behaviour.
- **JSON compliance:** the final answer passed `ScoutReport` validation on the
  first try, with no `AgentOutputValidationError` and no repair round, even
  with the runtime's "Never expose raw JSON" line (item 5). Putting the schema
  in the run message was enough.
- **Coverage check:** `binance_feed.scan(days=2)` returned exactly the same 2
  campaigns, so the model left nothing out. There were no DO_IT or MAYBE
  campaigns in this window. Both were trading competitions.

## 12. Upgrading 0.1.10 → 0.1.22 (2026-12-01)

Fresh venv, Python 3.12.16, `openminion==0.1.22`, `pydantic==2.14.1`. App code
still imports only from the `openminion` package root.

- **Break 1: plain `@tool` functions now need approval.** With no change, 2 of
  45 tests failed: every agent run ended on `"scout: Policy confirmation
  required. list_recent_campaigns Risk: write ... reply yes or allow_once ..."`
  and then failed `ScoutReport` validation. 0.1.22's decorator classifies a tool
  without `min_scope` as a local write of unknown reversibility, and the
  default action policy confirms it. With no `approval_callback` on
  `Agent.run`, the turn does not raise; it returns the prompt as the answer.
  `idempotent=True` (what we had) does not make a tool a read. Fix, as the
  decorator's docstring says: `@tool(min_scope="READ_ONLY", idempotent=True)`
  on `list_recent_campaigns`, `fetch_campaign_details` and `check_seen`.
  `mark_seen` stays a write; the app calls it directly, not the model.
  *Rough edge:* a blocked tool looks like a successful turn whose text is a
  confirmation prompt, so a headless SDK app only finds out through output
  validation. A typed error (or `run_state="awaiting_approval"`) would be
  easier to handle.
- **Break 2: a 100,000-token turn budget.** With the tool fix in, the first
  real run on OpenRouter (`openai/gpt-4.1-mini`) stopped after 41 s with the
  reply `"The task, messages and tool schemas exceed the remaining token
  budget. Split the task or increase its budget before continuing."`, again as
  text, not an exception. The budget (`profile.budgets.max_total_llm_tokens`,
  default 100,000) is spent by every LLM call in the turn, and the scout
  re-sends the fetched announcements on each step. The documented override is
  the env var `OPENMINION_BRAIN_MAX_TOTAL_LLM_TOKENS`, read when the runtime is
  built. The scout now sets it to 300,000 (or `SCOUT_MAX_TOTAL_TOKENS`) unless
  it is already set, and reports a budget stop as its own failure (exit 6)
  instead of a schema error. The successful run then used ~84k input + 5k
  output tokens.
- **More internal LLM calls per turn.** Against the mock server one scout turn
  is now 7 calls: 4 act calls, plus a `FreshnessContract` classifier before the
  tools, and `FinalizationStatus` and `ClosureJudgment` after. All of them
  count toward the token budget. `stats.llm_calls` now reports all 7 (item 8
  is better on 0.1.22: the real run also reported 7 calls and real token
  counts).
- **Prompt layout.** A `CURRENT TASK: absent (revision 0)` user message now comes
  before the run message. Our test assumed the run message was the first user
  message; it now searches all user messages.
- **Still true on 0.1.22** (re-checked with the mock server): instructions longer
  than ~650 characters are cut in the identity block (item 4: 2,134 characters
  in, about the first 690 kept); `output_type` alone does not put the schema in
  front of the model (item 5); `AgentRunResult.text` still starts with
  `"scout: "` (item 7).
- **New public exports.** The package root now also exports `Handoff` and
  `subagent`.
- **Setup presets.** `openminion setup --provider openrouter|cortensor-portal
  --no-chat` writes the same base URLs, key env names, 480 s Cortensor timeout
  and `provider_identity`, but per agent under `model_connections` with
  `provider_config_overrides`. The top-level `providers` block the scout writes
  still loads. A new `cortensor-router` preset targets a local router
  (`http://127.0.0.1:8080/api/v2/completions`, `gpt-oss-20b`).
- **Real run result (2026-12-01, `--days 3`):** 8 campaigns, 1 DO_IT (a Binance
  "Word of the Day" quiz) and 7 SKIP. 7 LLM calls, 9 tool calls, 88 s wall
  clock, under $0.04 for both attempts. The DO_IT keeps a "KYC required" red flag and an optional
  trading tier in its notes; that kind of verdict is what a second-pass
  verifier should check. Files: `runs/2026-12-01-openminion-0.1.22.log`,
  `-brief.md`, `-report.json`.

## 13. A verifier with `openminion.subagent` (0.1.22, 2026-12-01)

- **Which building block.** 0.1.22 has two delegation exports at the package
  root. `Handoff(target=agent)` turns a peer agent into a `transfer_to_<name>`
  tool that the *model* decides to call; its handler calls `target.run(message)`
  with no session or timeout of its own. `subagent(parent, ...)` builds a child
  `Agent` that the *app* runs, on the parent's runtime, with its own lineage
  ids, tool allow-list, `output_type` and bounded timeout. We want every
  DO_IT/MAYBE checked, not only the ones the model chooses to hand off, so the
  verifier uses `subagent` and the app loops over the campaigns. Each child run
  gets its own `session_id` (`<run>-verify-<code8>`) so it reads the
  announcement fresh.
- **What works.** The child only sees `fetch_campaign_details` (checked against
  the mock: no other scout tool reaches the provider in verifier requests). Its
  typed output validates like the parent's. Closing the child is a no-op; the
  parent's `with Agent(...)` block still owns the runtime, so the children must
  run inside it.
- **Same rules as the parent.** The child's instructions go into the same
  identity block, so they are kept under ~650 characters and the method and
  schema travel in the run message (items 4 and 5). The tool it gets still
  needs `min_scope="READ_ONLY"` (§12).
- **The model never has the last word.** Python lets the verifier confirm or
  downgrade, never upgrade (an attempted upgrade is ignored and noted), lowers a
  "downgrade" that kept the same verdict by one step, and downgrades to SKIP
  when `deadline_utc` has already passed. A failed child (`ProviderError`,
  `TurnTimeoutError`, `AgentOutputValidationError`) leaves the campaign
  "unverified" with its original verdict, and the brief is still written.
- **Real run.** With `openai/gpt-4.1-mini` the scout finished and the verifier
  child made its real OpenRouter call, which returned HTTP 402: the account had
  no credits left after the day's runs. OpenMinion surfaced it as a typed
  `ProviderError(code="PROVIDER_ERROR")` with the 402 text, and the scout marked
  the campaign "not verified" as designed. Two retries on
  `google/gemma-4-31b-it:free` were stopped by upstream 429s
  (`ProviderError(code="RATE_LIMITED")`). So the error path is proven on a real
  provider; a real confirm/downgrade verdict still needs a funded key or a
  quieter free-model window. Log: `runs/2026-12-01-verifier.log`.
- **Cost.** Each verification is one more short OpenMinion turn (fetch + answer
  plus 0.1.22's internal freshness/closure calls), so `--max-verify` (default 5)
  bounds it, and `--no-verify` turns it off.

## 14. Running it every day (2026-12-01)

- **Pick the model for the key you have.** The OpenRouter key used here has no
  purchased credits. Three `gpt-4.1-mini` runs (about $0.10 in total) went through, then the
  next request returned HTTP 402. The daily job therefore defaults to a free
  model and lets the repo variable `SCOUT_MODEL` switch to a paid one.
- **Free models need a retry.** `google/gemma-4-31b-it:free` returned upstream
  429s three times today (OpenMinion's `ProviderError(code="RATE_LIMITED")`,
  exit 2). The script retries once after 60 s on exit 2 and otherwise falls
  back to the keyless tools-only brief, so a bad provider day still leaves a
  brief and never marks campaigns as seen.
- **No secret, still useful.** With no `OPENROUTER_API_KEY` the job runs the
  `--dry-run` path (live Binance tools, no model), writes a warning to the job
  log and summary, and leaves `seen.json` alone, so the first real run after the
  secret is added still sees everything.

## 15. A second provider as a fallback: NEAR AI Cloud (2026-12-01)

- **No new client needed.** NEAR AI Cloud speaks the OpenAI API (`GET /v1/models`,
  `POST /v1/chat/completions`, Bearer key) at `https://cloud-api.near.ai/v1`, so it is
  just OpenMinion's `openai` provider block with another `base_url` and
  `api_key_env`, exactly like Cortensor Portal. We write it to its own
  `agents-near-ai.json` and open a fresh `Agent` on it; the primary config is untouched.
- **What counts as "provider failed".** OpenMinion turns OpenRouter's 402 into
  `ProviderError(code="PROVIDER_ERROR")` and 429 into `code="RATE_LIMITED"`; both carry
  `details["status_code"]`. We fall back on any `ProviderError`, never on
  `TurnTimeoutError`, bad JSON or the token budget (another provider would not fix those).
- **Verifier-only failures.** The 402 earlier today hit only the verifier subagent, after the
  scout had finished. Re-running the scout would waste the good report, so only the failed
  campaigns are re-verified. `openminion.subagent(parent, ...)` only borrows
  `parent`'s runtime, so a NEAR `Agent` that never runs a turn of its own works as the parent.
- **Pick a non-reasoning model for the tool loop.** `/v1/models` listed 65 models with prices.
  The cheapest tool-calling one, `z-ai/glm-5.3-flash` ($0.08 / $0.50 per M tokens), answered a
  test tool call fine, but its reasoning made each scout step ~20 s and the real turn hit the
  300 s deadline after the first 5 tool calls (attempt 1 in the log).
  `openai/gpt-4.1-mini` on NEAR ($0.40 / $1.60 per M) finished scout + verifier in 159 s,
  ~84k input tokens (about $0.04), so it is the default; `NEAR_AI_MODEL` changes it.
- **Real result.** OpenRouter free Gemma answered 429 again, the fallback fired, and the NEAR
  verifier subagent gave the first real-model verdict: DO IT → MAYBE on the Binance
  "Word of the Day" quiz (part of the reward needs trading volume). `runs/2026-12-01-near-fallback.log`.
- **Daily job.** With `NEAR_AI_API_KEY` set the shell's own 60 s retry is skipped (the Python run
  already tried a second provider once), which keeps NEAR spend to at most one run per day.

## 16. More exchanges: OKX, Bitget, and why not Bybit (2026-12-01)

Not OpenMinion findings; they decide what the tools can see.

- **Bybit: skipped.** `https://api.bybit.com/v5/announcements/index` (the documented public
  announcements API) and the mirrors `api.bytick.com`, `api.bybit.nl`, `api.bybit.eu`,
  `api.bybitglobal.com` all answer HTTP 403 "The Amazon CloudFront distribution is configured to
  block access from your country" to this sandbox; `api.bybit.kz` answers an HTML block page.
  GitHub's runners are US-hosted too, so a Bybit feed would fail every day. No module was added.
- **OKX: works, but by region.** `/api/v5/support/announcements` is public JSON (20 per page,
  `pTime` in ms, `totalPage`). It serves the site your IP routes to: from a US IP
  `www.okx.com` returns OKX US categories (`trading-updates-us-aus`, links under `/en-us/help/`)
  and `annType=announcements-latest-events` is rejected ("Parameter annType error");
  `my.okx.com` gives EEA categories, `tr.okx.com` Turkey's (with `latest-events`). The newest US
  item was 39 days old, so a 3-day window finds 0. The scan flags the US site in `errors` (shown
  in the brief) and `OKX_HOST` switches site. Quick repeats answer `code 50011 Too Many
  Requests`, so pages are spaced 1.2 s apart. Help articles are server-rendered: the body is the
  page's `<article>`.
- **Bitget: works.** `api.bitget.com/api/v2/public/annoucements` (Bitget's own spelling) with
  `language=en_US`; `limit` above 10 answers `40017`; older pages via `cursor=<last annId>`.
  The documented `annType=trading_competitions_promotions` returned an empty list (also for a
  30-day window), so the feed pages through all types and keeps news, listings and promotions,
  dropping maintenance, delistings, parameter changes and the many "spot copy trade now supports
  X/USDT" posts. Article pages are server-rendered; the body is the element marked
  `data-article-content="true"`.
- **Times.** Bitget and OKX write `(UTC+8)`. The old regex read `2026-12-04 09:00 (UTC+8)` as
  09:00 UTC; it now subtracts the offset. OKX's "October 4, 2026, 00:00 (UTC+8)" style is not parsed
  into `times`; the text still reaches the model.
- **Real smoke run** (tools only, `--days 3`): Binance 9, Bitget 3, OKX 0 (US site).

## 17. KuCoin feed (2026-12-01)

Not an OpenMinion finding; it widens what the tools can see.

- **KuCoin: works, no key, from a US IP.** `https://api.kucoin.com/api/v3/announcements?annType=activities&lang=en_US&pageSize=20`
  answers `code "200000"` with `data.items` (annId, annTitle, `annType` as a **list** such as
  `["latest-announcements", "activities"]`, annDesc, annUrl, `cTime` in ms) plus `totalPage`.
  Older pages via `currentPage=N`; `startTime`/`endTime` (ms) also filter. With no time filter it
  returns about the last month: 10 activities on 2026-12-01.
- **No id-to-URL rule.** Announcement URLs are title slugs (`/announcement/en-gaib-gaib-listing-...`),
  not ids, so the feed remembers `annId → annUrl` from the scan, and an unknown `kucoin:<annId>`
  re-reads the list to find its page. Pages are server-rendered; the body is the `<article>`.
- **The article page shows the publish time in UTC+8** (`2026/11/27 16:50:00` for `cTime`
  08:50 UTC), so `published_utc` comes from the API's `cTime`, not the page.
- **Most "Giveaway" campaigns need trading.** KuCoin's listing campaigns (GAIB, KNTQ, VERITY)
  are titled "Giveaway" but each pool needs spot trading volume (for example $250 of GAIB); the
  tools-only heuristics already mark them SKIP from the body text.
- **Times.** KuCoin writes "From 12:00 on November 27, 2026, to 12:00 on December 7, 2026 (UTC)";
  like OKX's long form, it is not parsed into `times`, but the text reaches the model.
- **Real smoke run** (tools only, `SCOUT_EXCHANGES=kucoin`): `--days 3` listed 1 (a Pix payments
  notice), `--days 7` listed 4 (the Pix notice and 3 listing campaigns, all SKIP). Log:
  [`runs/2026-12-01-kucoin-smoke.log`](runs/2026-12-01-kucoin-smoke.log).

## 18. Global by default, one optional country (2026-12-01)

Not an OpenMinion finding; a product decision recorded so the prompts make sense.

- The first versions hard-coded one country (Nigeria) in the scout prompt, the verifier prompt,
  the `nigeria` JSON field, the dry-run heuristic and the brief. Now `SCOUT_COUNTRY` (or
  `--country`) sets it and **empty means global**: region limits go to red flags and never make
  a campaign SKIP on their own. With a country set, a campaign is SKIP only when it excludes that
  country (or a group that clearly contains it).
- The JSON field is now `region` (`available` / `excluded` / `unclear`); Pydantic's
  `AliasChoices("region", "nigeria")` keeps older briefs loadable, and the verifier still accepts
  an `aspect` of `nigeria`.
- The prompt text is built per run from the setting, so the identity block stays short
  (item 4): the scout instructions are 413 characters, the verifier's 369.
- Still fixed: times are shown in WAT (UTC+1). That is a display choice, not a filter.

## 19. Cortensor Portal as the verifier provider (2026-12-01)

Hosted Portal: `https://api.cortensor.app/v1`, OpenAI-compatible, Bearer key. `GET /v1/models`
lists `gemma4`, `oss-120b`, `oss-20b`, `qwen` (oss-120b is disabled for use). Free plan: 100
requests per 2 h, 1,000 per 7 days, so we kept to 3 direct probes and 3 verifier attempts.

- **Direct calls work, slowly.** gemma4 text with `max_tokens` 200: 200 in 35.6 s but empty
  `content` and `finish_reason=length` (the tokens went somewhere we cannot see; give it room).
  oss-20b text: correct JSON in 79.7 s. gemma4 with one tool and `tool_choice=auto`: a correct
  `tool_calls` entry in 89.5 s. So "no tool calling on hosted routes" was not what we saw for a
  tiny request.
- **Through OpenMinion, the verifier never finished** (scout on NEAR AI `openai/gpt-4.1-mini`,
  `--days 3`, global, 4 exchanges, 1 MAYBE to verify, `--max-verify 1`):
  1. gemma4, full run: `ProviderError TIMEOUT ... HTTP 504` after about 130 s.
  2. gemma4, verifier only (`scripts/verify_saved.py` on the saved report): `PROVIDER_ERROR ...
     HTTP 502: Model returned a function that was not advertised in this request` after 78 s.
     The Portal gateway checks tool names, and gemma4 called one it was not given.
  3. oss-20b, verifier only: `HTTP 504` after 124 s.
  A 504 at about 2 minutes on every larger request points to a gateway limit shorter than
  OpenMinion's 480 s provider timeout; the verifier turn (identity block, tool schema, the
  structured `submit_output` step) is far bigger than the probes.
- **What held up:** the failure stayed contained. Each check came back `unverified` with the
  original verdict and the provider error in the brief and `-verify.json`; the run exited 0. With
  OpenRouter as the scout and NEAR AI as the fallback, Portal provider errors on the verifier are
  re-checked on NEAR AI (finding 15).
- **Wiring:** `SCOUT_VERIFIER_PROVIDER=cortensor-portal` (+ `CORTENSOR_API_KEY`) runs the verifier
  on a separate parent `Agent` built from a Portal config; `openminion.subagent` borrows that
  runtime, so the scout and the verifier can use different providers in one run. In the daily
  workflow it is opt-in (repo variable) and capped at 2 checks of 300 s.
- **Next to try:** a shorter verifier turn for Portal (pre-fetched announcement text, no tools,
  plain JSON reply), and `qwen`, which we did not try to stay inside the request budget. Done
  in §20.

## 20. A "lite" verifier for Portal, and what a tool-less OpenMinion turn still sends (2026-12-01)

We built `SCOUT_VERIFIER_MODE=lite`, which is automatic when the verifier runs on
`cortensor-portal`. Python fetches the announcement and trims it to the rule, reward and time
lines (2,500 characters at most). `openminion.subagent(..., tools=[], output_type=Verification)`
then gets a short prompt and asks for one small JSON object. The verifier's own runtime has
`timeout_seconds` 110 and `max_tokens` 1,500 in its `openai` provider block; the adapter sends
`max_tokens` when a request has none of its own.

**What OpenMinion still sends with `tools=[]`** (seen on the mock server,
`tests/test_verifier_lite.py`):

- **Entry call:** no `tools` key at all, so the 502 "function not advertised" can't happen there.
  But the system message is about 7.9 KB before our prompt: the task-update contract, the
  `enabled_tools` list of built-in tools, the `[TASK HEADER]` style overrides and the active
  state JSON. Our lite prompt (about 3.4 KB, or about 1.9 KB with a 900-character excerpt) is the
  smaller part.
- **Freshness classifier:** a second request after the entry call, with
  `tool_choice=submit_output`, because a tool-less entry reply has no typed freshness contract
  (`loop/orchestration.py::_apply_entry_freshness`). If it fails, the turn continues
  (`classifier_failed`). It still costs one more Portal request, and 2 if the reply isn't valid.
  We found no setting to turn it off; the only skip is a message that starts with a registered
  tool name.

**Real Portal runs** ([`runs/2026-12-01-portal-lite.log`](runs/2026-12-01-portal-lite.log), saved
report with 1 MAYBE pick, `scripts/verify_saved.py`; first 4 attempts, then a final round below):

1. oss-20b, lite, SDK: client timeout at 110 s on the entry request.
2. qwen, lite, SDK: client timeout at 110 s on the entry request.
3. oss-20b, lite, **direct** (`SCOUT_LITE_TRANSPORT=direct`: one plain OpenAI-compatible request,
   no OpenMinion), 3.4 KB prompt: client timeout at 110 s.
4. oss-20b, lite, direct, 900-character excerpt (1.9 KB prompt), `max_tokens` 1,000, 118 s timeout:
   **HTTP 200 in 103.5 s, but `content` was empty.** We didn't record `finish_reason` in that
   build. It's most likely `length`: the reasoning used up the token limit, as gemma4 did with
   `max_tokens` 200 in §19. The client now records `finish_reason`, `completion_tokens` and the
   content length.

**Final round (same day, 2 verifier attempts + 1 sanity call):**

5. oss-20b, lite, direct, 600-character excerpt, `max_tokens` 3,000, 118 s timeout:
   **HTTP 200 in 97.2 s, `finish_reason=stop`, 778 completion tokens, 363 characters of content.
   The first real verifier answer from Portal:** `downgrade`, MAYBE → SKIP, "Referral
   trading/deposit required for points, violates no-trade rule". It still failed validation: the
   model copied the prompt's placeholder `"aspect":"cost|trading_volume|kyc|region|deadline"`
   literally into a check. We fixed that after the run: the lite prompt now shows one aspect per
   check and says "exactly one word", and `VerifierCheck` keeps the first valid name from a
   copied placeholder (or `other`), so one bad label can't throw away a valid verdict. The run
   kept only the start of the reply, so it wasn't re-parsed with the fix, and it wasn't re-run.
6. gemma4, lite, **SDK**, same limits, with the fix: client timeout (127 s turn), no response, so
   no `finish_reason`.

**Sanity call:** one plain request to oss-20b, no system message, "Reply with the word OK",
`max_tokens` 20: **HTTP 200 in 30.7 s**, `finish_reason=length`, 72 prompt tokens, 20 completion
tokens, `content` empty. The message had a separate `reasoning` field that took all 20 tokens.

**What it means:** Portal works. Even a tiny prompt takes about 30 s, and latency grows with the
request; the gateway cuts at about 124 s. oss-20b is a reasoning model, so a low `max_tokens` is
spent before any `content` (attempt 4 and the sanity call). With room to reason (3,000) and a short
excerpt (600 characters) it gave a sensible verdict in 97 s (attempt 5), which is close to the
limit. Through OpenMinion, the same small prompt still gets about 7.9 KB of system context plus a
freshness classifier request, and no SDK turn finished on the hosted Portal on 2026-12-01. Every
failure left the pick `unverified` with its original verdict, and the brief still came out.

**Next to try:** the direct call again with the fixed prompt (600 characters, `max_tokens`
3,000). Upstream, a way to skip the freshness classifier and trim the runtime context for a typed,
tool-less subagent would help every slow provider.

## 21. Low reasoning gets Portal checks through (2026-12-06)

- **What happened:** the fixed lite prompt (§20) on oss-20b, direct transport, timed out 3 of 3
  times at 118 s. Adding `Reasoning: low` to the system prompt plus `reasoning_effort: "low"`
  (`SCOUT_LITE_REASONING`, now the default for the direct transport) made 2 of 2 checks validate,
  in 46.4 s and 64.8 s, both correct downgrades. A plain "Reply with the word OK" call answered
  normally the same afternoon, so Portal itself was up.
- **Why it matters:** on Portal, oss-20b's reasoning length, not the prompt size, decides whether a
  reply fits under the ~124 s gateway limit.
- **Actionable feedback:** let `openminion setup` / provider blocks pass a reasoning effort for
  gpt-oss models, and document the gateway limit on the Portal page.
- **Logs:** [`runs/2026-12-06-portal-rerun.log`](runs/2026-12-06-portal-rerun.log).

## Data-source quirks (not OpenMinion)

- The Binance article **detail** endpoint
  (`/bapi/apex/v1/public/apex/cms/article/detail/query?articleCode=...`) returns
  `{"success": true, "data": null}` unless you send the header `clienttype: web`.
- Announcement bodies are a JSON rich-text tree (`node`/`tag`/`child`), not
  HTML. We flatten it to text and render tables as `a | b`. Times appear as
  `YYYY-MM-DD HH:MM (UTC)`; WAT is UTC+1 all year.
