"""The OpenMinion agent: tools in, typed ScoutReport out."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from openminion import (
    Agent,
    AgentOutputValidationError,
    ProviderError,
    TurnTimeoutError,
)

from . import region, tools
from typing import Callable

from .config import ProviderChoice, lite_transport, verifier_mode, write_config
from .models import ScoutReport, schema_hint
from .timeutil import WAT
from .verifier import VERIFIER_INSTRUCTIONS, verify_report

# openminion 0.1.22 caps every turn at 100,000 LLM tokens (prompt + tool output,
# summed over all calls, including its own internal classifier/closure calls).
# A full scout turn re-sends the announcements on each step and goes over that,
# and the turn then ends with a plain-text "exceed the remaining token budget"
# reply instead of an exception. The documented env override is read when the
# runtime is built, so it is set (unless the user set it) before Agent(...).
BUDGET_ENV = "OPENMINION_BRAIN_MAX_TOTAL_LLM_TOKENS"
DEFAULT_TURN_TOKENS = 300_000
_BUDGET_MARKERS = ("exceed the remaining token budget", "exceed the remaining token budget.")


def apply_turn_token_budget(env: dict | None = None) -> int:
    env = os.environ if env is None else env
    wanted = (env.get("SCOUT_MAX_TOTAL_TOKENS") or "").strip() or str(DEFAULT_TURN_TOKENS)
    env.setdefault(BUDGET_ENV, wanted)
    return int(env[BUDGET_ENV])


# Kept short on purpose: in openminion 0.1.10 `Agent(instructions=...)` lands in
# the [IDENTITY] block, which is truncated to roughly 640-890 characters
# depending on the brain phase (WHAT_WE_LEARNED.md, finding 4; still true in 0.1.22). The full method
# and the JSON schema therefore travel in the run message instead.
INSTRUCTIONS = (
    "You are Airdrop Scout, a careful, read-only triage agent for Binance, OKX, Bitget and KuCoin "
    "campaign announcements. Your user only does campaigns that are free or cost under $1, with "
    "no trading volume; the task message says which country, if any, they must be open to. "
    "Times are shown in WAT (UTC+1). Use the tools to read the real "
    "announcements, never invent facts, and when asked for JSON reply with JSON only."
)

TASK = """Now is {now}.
Task: scout exchange campaigns (Binance, OKX, Bitget, KuCoin) from the last {days} day(s) for my user and
return a JSON report. Apply the same rules to every exchange.

User profile:
- {country_line};
- total spend must be FREE or under $1;
- will NOT trade for volume, use futures, deposit more than $1, stake, or buy tokens;
- happy to post on Binance Square, do quizzes, check-ins, learn-and-earn, votes, red packets,
  or hold a tiny balance (< $1).

Method:
1. Call list_recent_campaigns(days={days}); if next_offset is not null call it again with that
   offset. Ignore items with "seen": true. Copy each item's code and exchange exactly.
2. For each remaining campaign that could plausibly fit, call fetch_campaign_details(url_or_code=<code>)
   and read text_chunks, eligibility_lines and times. Titles that obviously require trading/deposits
   can be marked SKIP without fetching. Fetch at most {max_details} announcements.
3. Verdict per campaign:
   DO_IT = free or < $1, no trading volume, {country_ok}.
   MAYBE = probably fits but something important is unclear (region list not shown, cost unclear).
   SKIP  = needs trading volume / deposits / > $1{country_skip}.
   {region_rule}
4. deadline_utc = campaign END exactly as written in UTC, format 'YYYY-MM-DD HH:MM'; '' if none.
   Do not convert to WAT; the app does that.
5. red_flags: e.g. KYC required, tiny reward per user, lottery-only, referral spam, off-platform links,
   first-come-first-served, locked/vested rewards, vague terms.
6. Include every unseen campaign (SKIPs too).

FINAL ANSWER: only a JSON object (no prose, no code fences) matching this JSON schema:
{schema}"""

@dataclass
class RunOutcome:
    ok: bool
    report: ScoutReport | None = None
    error_kind: str = ""
    error: str = ""
    raw_text: str = ""
    session_id: str = ""
    stats: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    verifications: list = field(default_factory=list)  # list[verifier.VerificationRecord]
    provider: str = ""        # "<preset>:<model>" that produced this outcome
    status_code: int | None = None  # HTTP status of a provider failure, when OpenMinion reports it
    attempts: list = field(default_factory=list)  # one dict per provider tried, in order
    # What list_recent_campaigns saw during the answering run (tools.FEED_LOG): feed errors, the
    # exchanges checked and those that could not be read. feed_outage = no exchange could be read.
    feed_errors: list = field(default_factory=list)
    feeds_checked: list = field(default_factory=list)
    feeds_failed: list = field(default_factory=list)
    feed_outage: bool = False


def label(choice: ProviderChoice) -> str:
    return f"{choice.preset}:{choice.model}"


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _status_of(exc: ProviderError) -> int | None:
    try:
        return int((exc.details or {}).get("status_code"))
    except (TypeError, ValueError):
        return None


def build_message(days: int, max_details: int = 8, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    c = region.country()
    return TASK.format(now=now.astimezone(WAT).strftime("%Y-%m-%d %H:%M WAT"), days=days,
                       max_details=max_details, schema=schema_hint(),
                       country_line=region.profile_line(),
                       country_ok=f"{c} not excluded" if c else "open in any region (global mode)",
                       country_skip=f", or {c} is excluded" if c else "",
                       region_rule=region.region_rule())


def _config_name(choice: ProviderChoice, primary: bool) -> str:
    return "agents.json" if primary else f"agents-{choice.preset}.json"


def _run_once(choice: ProviderChoice, *, config_dir: Path, config_name: str, days: int,
              timeout_seconds: float, session_id: str, max_details: int, force_list_tool: bool,
              verify: bool, max_verify: int, verify_timeout_seconds: float,
              verifier: ProviderChoice | None = None) -> RunOutcome:
    """One bounded agent run with an explicit session, deadline and clean close."""
    tools.FEED_LOG.reset()        # feed errors are per run: a fallback re-run starts clean
    config_path = write_config(choice, config_dir, config_name)
    apply_turn_token_budget()
    if verify and verifier is None and verifier_mode(choice.preset) == "lite":
        # Lite verifier (default on Cortensor Portal): it needs its own runtime with the short client
        # timeout and max_tokens, so it runs after the scout on a separate parent like below.
        verifier = choice
    try:
        # `with` closes the runtime the Agent created, even on errors.
        with Agent(
            name="airdrop_scout",
            config_path=str(config_path),
            agent_id="scout",
            instructions=INSTRUCTIONS,
            output_type=ScoutReport,
            tools=tools.AGENT_TOOLS,
            forced_tools=["list_recent_campaigns"] if force_list_tool else None,
            session_id=session_id,
        ) as agent:
            result = agent.run(build_message(days, max_details), timeout_seconds=timeout_seconds)
            records = []
            if verify and result.output is not None and verifier is None:
                # Second pass: one openminion.subagent per DO_IT / MAYBE, on this runtime.
                records = verify_report(agent, result.output, session_prefix=session_id,
                                        timeout_seconds=verify_timeout_seconds, max_verify=max_verify)
    except ProviderError as exc:
        return RunOutcome(False, error_kind="provider",
                          error=f"{exc.code}: {exc.message} details={json.dumps(exc.details, default=str)[:600]}",
                          session_id=session_id, status_code=_status_of(exc))
    except TurnTimeoutError as exc:
        return RunOutcome(False, error_kind="timeout", error=str(exc), session_id=session_id)
    except AgentOutputValidationError as exc:
        raw = exc.raw_text or ""
        if any(m in raw for m in _BUDGET_MARKERS):
            return RunOutcome(False, error_kind="budget",
                              error=f"OpenMinion turn token budget exhausted ({BUDGET_ENV}="
                                    f"{os.environ.get(BUDGET_ENV)}); raise SCOUT_MAX_TOTAL_TOKENS "
                                    f"or lower --max-details",
                              raw_text=raw, session_id=session_id)
        salvaged = salvage_report(raw)
        if salvaged is None:
            return RunOutcome(False, error_kind="validation", error=str(exc)[:1000],
                              raw_text=raw, session_id=session_id)
        # The model answered with a valid report wrapped in a label or prose (e.g. NEAR AI's
        # "scout: {...}" on 2026-12-08). Keep it; the inline verifier's runtime is closed, so
        # the second pass runs on a fresh parent on the same provider.
        _stderr(f"[scout] reply had text around the JSON; recovered the report ({label(choice)})")
        records = []
        if verify:
            records = _verify_on(verifier or choice, salvaged, config_dir=config_dir,
                                 session_id=f"{session_id}-verify", max_verify=max_verify,
                                 verify_timeout_seconds=verify_timeout_seconds)
        return RunOutcome(True, report=salvaged, raw_text=raw, session_id=session_id,
                          metadata={"salvaged_json": True}, verifications=records)
    for r in records:
        r.provider = label(choice)
    if verify and result.output is not None and verifier is not None:
        # Second pass on another provider (SCOUT_VERIFIER_PROVIDER, e.g. Cortensor Portal): a parent
        # Agent on that config that never runs a turn itself; openminion.subagent borrows its runtime.
        records = _verify_on(verifier, result.output, config_dir=config_dir,
                             session_id=f"{session_id}-{verifier.preset}", max_verify=max_verify,
                             verify_timeout_seconds=verify_timeout_seconds)
    return RunOutcome(True, report=result.output, raw_text=result.text,
                      session_id=result.session_id or session_id,
                      stats=result.stats, metadata=result.metadata, verifications=records)


def salvage_report(raw: str) -> ScoutReport | None:
    """A ScoutReport from a reply that has the JSON object plus a label, fences or prose around it.
    None when there is no object or it does not validate (then it stays a validation failure)."""
    import re
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    body = t[start:end + 1]
    # strict=False accepts raw newlines/tabs inside strings; the second try drops trailing commas.
    for candidate in (body, re.sub(r",\s*([}\]])", r"\1", body)):
        try:
            return ScoutReport.model_validate(json.loads(candidate, strict=False))
        except Exception:  # noqa: BLE001 - bad JSON or wrong shape: try the next form
            continue
    return None


def _attempt(choice: ProviderChoice, out: RunOutcome, stage: str) -> dict:
    return {"stage": stage, "provider": label(choice), "ok": out.ok, "error_kind": out.error_kind,
            "status_code": out.status_code, "error": out.error[:300]}


def _is_provider_failure(record) -> bool:
    return record.status == "unverified" and (record.error or "").startswith("ProviderError")


def _reverify_on(fallback: ProviderChoice, report: ScoutReport, failed: list, *, config_dir: Path,
                 session_id: str, max_verify: int, verify_timeout_seconds: float) -> list:
    """Re-run the verifier subagent on `fallback` for campaigns whose check hit a provider error.
    The parent here is a fresh Agent on the fallback config that never runs a turn itself:
    openminion.subagent only borrows its runtime."""
    codes = {r.code for r in failed}
    sub = report.model_copy(update={"campaigns": [c for c in report.campaigns if c.code in codes]})
    config_path = write_config(fallback, config_dir, _config_name(fallback, primary=False))
    try:
        with Agent(name="airdrop_scout", config_path=str(config_path), agent_id="scout",
                   instructions=VERIFIER_INSTRUCTIONS, session_id=session_id) as parent:
            records = verify_report(parent, sub, session_prefix=session_id,
                                    timeout_seconds=verify_timeout_seconds, max_verify=max_verify)
    except ProviderError as exc:  # the fallback runtime itself could not start
        for r in failed:
            r.notes.append(f"{label(fallback)} fallback failed too: {exc.code}: {exc.message}"[:300])
        return failed
    for r in records:
        r.provider = label(fallback)
        r.notes.append("re-verified on the fallback provider after a provider error")
    return records


def _verify_on(verifier: ProviderChoice, report: ScoutReport, *, config_dir: Path, session_id: str,
               max_verify: int, verify_timeout_seconds: float, mode: str | None = None) -> list:
    """Verifier subagents on `verifier`'s own runtime. mode None = verifier_mode(preset): lite on
    Cortensor Portal (pre-fetched excerpt, no tools, client timeout under the gateway's limit)."""
    mode = mode or verifier_mode(verifier.preset)
    if mode == "lite" and lite_transport() == "direct":
        return _verify_direct(verifier, report, session_id=session_id, max_verify=max_verify,
                              verify_timeout_seconds=verify_timeout_seconds)
    config_path = write_config(verifier, config_dir, f"agents-verifier-{verifier.preset}"
                               + ("-lite" if mode == "lite" else "") + ".json", lite=mode == "lite")
    try:
        with Agent(name="airdrop_scout", config_path=str(config_path), agent_id="scout",
                   instructions=VERIFIER_INSTRUCTIONS, session_id=session_id) as parent:
            records = verify_report(parent, report, session_prefix=session_id,
                                    timeout_seconds=verify_timeout_seconds, max_verify=max_verify,
                                    mode=mode)
    except ProviderError as exc:  # the verifier runtime itself could not start
        from .verifier import reconcile
        now = datetime.now(timezone.utc)
        records = [reconcile(c, None, now=now, error=f"ProviderError {exc.code}: {exc.message}"[:300])
                   for c in report.campaigns if c.verdict in ("DO_IT", "MAYBE")][:max_verify]
    for r in records:
        r.provider = label(verifier)
        r.mode = r.mode or mode
    return records


def _verify_direct(verifier: ProviderChoice, report: ScoutReport, *, session_id: str, max_verify: int,
                   verify_timeout_seconds: float) -> list:
    """Lite verifier over a plain OpenAI-compatible call (SCOUT_LITE_TRANSPORT=direct): no
    OpenMinion runtime, so it does NOT count as SDK usage; kept as a fallback for slow gateways."""
    from .config import build_config
    from .verifier import direct_child_factory
    block = next(iter(build_config(verifier, lite=True).get("providers", {}).values()), {})
    key = os.environ.get(block.get("api_key_env") or "", "")
    make_child = direct_child_factory(base_url=block["base_url"], api_key=key, model=verifier.model,
                                      timeout=block["timeout_seconds"], max_tokens=block["max_tokens"])
    records = verify_report(None, report, session_prefix=session_id, timeout_seconds=verify_timeout_seconds,
                            max_verify=max_verify, mode="lite", make_child=make_child)
    for r in records:
        r.provider = label(verifier)
        r.notes.append("lite-direct: plain OpenAI-compatible request, not through OpenMinion")
    return records


def run_scout(choice: ProviderChoice, *, config_dir: Path, days: int = 2,
              timeout_seconds: float = 600, session_id: str | None = None,
              max_details: int = 8, force_list_tool: bool = True,
              verify: bool = True, max_verify: int = 5,
              verify_timeout_seconds: float = 120,
              fallback: ProviderChoice | None = None,
              fallback_timeout_seconds: float | None = None,
              verifier: ProviderChoice | None = None,
              log: Callable[[str], None] = _stderr) -> RunOutcome:
    """Scout + verifier on `choice`; on a provider error, once more on `fallback`.

    - The scout turn fails with ProviderError (HTTP 402 no credit, 429 rate limit, 5xx or any
      other provider error): the whole run (scout and verifier) is retried once on `fallback`.
    - The scout succeeds but some verifier subagents hit a provider error: only those
      campaigns are re-verified once on `fallback` (the scout's report is kept).
    - `fallback` is None (NEAR_AI_API_KEY unset): behaviour is unchanged; the caller's
      tools-only fallback still applies.
    Timeouts, bad JSON and the token budget are not provider errors and never fall back.
    """
    session_id = session_id or f"airdrop-scout-{datetime.now(WAT).strftime('%Y%m%d-%H%M%S')}"
    common = dict(config_dir=config_dir, days=days, max_details=max_details,
                  force_list_tool=force_list_tool, verify=verify, max_verify=max_verify,
                  verify_timeout_seconds=verify_timeout_seconds, verifier=verifier)
    out = _run_once(choice, config_name=_config_name(choice, True), timeout_seconds=timeout_seconds,
                    session_id=session_id, **common)
    out.provider = label(choice)
    attempts = [_attempt(choice, out, "scout")]
    if not out.ok and out.error_kind == "provider":
        if fallback is None:
            log(f"[fallback] {label(choice)} provider error (HTTP {out.status_code or '?'}); "
                "no fallback provider configured (NEAR_AI_API_KEY unset)")
        else:
            log(f"[fallback] {label(choice)} provider error (HTTP {out.status_code or '?'}); "
                f"retrying scout + verifier once on {label(fallback)}")
            primary_error = out.error
            out = _run_once(fallback, config_name=_config_name(fallback, False),
                            timeout_seconds=fallback_timeout_seconds or timeout_seconds,
                            session_id=f"{session_id}-{fallback.preset}", **common)
            out.provider = label(fallback)
            attempts.append(_attempt(fallback, out, "scout"))
            if not out.ok:
                out.error = f"{out.error} (after primary {label(choice)} failed: {primary_error[:200]})"
    elif out.ok and fallback is not None:
        failed = [r for r in out.verifications if _is_provider_failure(r)]
        if failed:
            log(f"[fallback] {len(failed)} verifier check(s) on {label(choice)} hit a provider error; "
                f"re-verifying them once on {label(fallback)}")
            redo = {r.code: r for r in _reverify_on(
                fallback, out.report, failed, config_dir=config_dir,
                session_id=f"{session_id}-{fallback.preset}", max_verify=max_verify,
                verify_timeout_seconds=fallback_timeout_seconds or verify_timeout_seconds)}
            out.verifications = [redo.get(r.code, r) for r in out.verifications]
            attempts.append({"stage": "verifier", "provider": label(fallback),
                             "ok": not any(_is_provider_failure(r) for r in redo.values()),
                             "rechecked": sorted(redo)})
    out.attempts = attempts
    for k, v in tools.FEED_LOG.as_dict().items():
        setattr(out, k, v)
    if out.feed_errors:
        log(f"[feeds] {len(out.feed_errors)} feed error(s); could not read: "
            f"{', '.join(out.feeds_failed) or 'none'}" + (" (TOTAL OUTAGE)" if out.feed_outage else ""))
    log(f"[provider] answered by {out.provider if out.ok else 'none'}"
        + (f" (verifier: {', '.join(sorted({r.provider for r in out.verifications if r.provider}))})"
           if out.verifications else ""))
    return out
