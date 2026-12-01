"""Second-pass verifier: an OpenMinion subagent re-reads each DO_IT / MAYBE
announcement and confirms or downgrades the scout's verdict.

Building block: `openminion.subagent(parent, ...)` (package root, 0.1.22). The
child runs on the parent's runtime (same provider config, no second runtime to
start or close) with its own lineage ids, its own tool allow-list (only
`fetch_campaign_details`), its own typed `output_type=Verification`, its own
timeout, and here also its own session id per campaign, so it reads the
announcement fresh instead of inheriting the scout's conversation.

The model may only confirm or downgrade. Python enforces that (an "upgrade" is
ignored) and also downgrades to SKIP when the deadline has already passed, so
the time check never depends on the model.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from openminion import AgentOutputValidationError, ProviderError, TurnTimeoutError, subagent

from . import region, tools
from .models import CampaignVerdict, ScoutReport, Verification, verification_schema_hint
from .timeutil import WAT

RANK = {"DO_IT": 0, "MAYBE": 1, "SKIP": 2}

# Short on purpose: the identity block is cut at ~650 characters (WHAT_WE_LEARNED.md, item 4).
VERIFIER_INSTRUCTIONS = (
    "You are the Airdrop Scout verifier. You re-read one exchange announcement with "
    "fetch_campaign_details and check another agent's verdict for a user who only does "
    "campaigns that are free or under $1 with no trading volume (country rule: see the task). "
    "You can confirm the "
    "verdict or downgrade it, never upgrade. Use only facts from the announcement. "
    "Reply with JSON only."
)

VERIFY_TASK = """VERIFY CAMPAIGN {code}
Now is {now}.
The scout gave this verdict (JSON):
{verdict}

Do this:
1. Call fetch_campaign_details(url_or_code="{code}") and read text_chunks, eligibility_lines and times.
2. Check each aspect and say ok true/false with a short note quoting the announcement:
   cost (total the user must spend is free or under $1), trading_volume (is trading, a deposit, a
   net purchase or staking REQUIRED for the main reward), kyc (is identity verification required),
   region ({region_check}), deadline (end time in UTC; already passed?).
3. Decide: action "confirm" keeps the verdict; action "downgrade" lowers it
   (DO_IT -> MAYBE when something important is unclear or only partly fits; -> SKIP when a hard rule fails:
   cost >= $1, required trading/deposit{region_hard}, or deadline passed). KYC alone is not a hard
   rule (the user has a verified account) but note it. Never upgrade.
4. final_verdict = the verdict after your decision; reason = one sentence.

FINAL ANSWER: only a JSON object (no prose, no code fences) matching this JSON schema:
{schema}"""


@dataclass
class VerificationRecord:
    code: str
    title: str
    original_verdict: str
    final_verdict: str
    status: str  # confirmed | downgraded | unverified
    reason: str
    checks: list[dict] = field(default_factory=list)
    error: str = ""
    session_id: str = ""
    notes: list[str] = field(default_factory=list)
    provider: str = ""  # "<preset>:<model>" whose subagent produced this record

    def to_dict(self) -> dict:
        return asdict(self)


def build_verify_message(c: CampaignVerdict, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    country = region.country()
    return VERIFY_TASK.format(
        code=c.code,
        now=now.astimezone(WAT).strftime("%Y-%m-%d %H:%M WAT") + " (" + now.strftime("%Y-%m-%d %H:%M UTC") + ")",
        verdict=c.model_dump_json(),
        schema=verification_schema_hint(),
        region_check=(f"is {country} or a group containing it restricted?" if country
                      else "global mode: note any region limits; ok=true unless the campaign is "
                           "closed to every region"),
        region_hard=f", {country} excluded" if country else "",
    )


def _deadline_passed(deadline_utc: str, now: datetime) -> bool:
    try:
        end = datetime.strptime(deadline_utc.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        return False
    return end < now


def reconcile(c: CampaignVerdict, v: Verification | None, *, now: datetime,
              error: str = "", session_id: str = "") -> VerificationRecord:
    """Turn a model Verification into a record, enforcing confirm-or-downgrade in Python."""
    notes: list[str] = []
    if v is None:
        final, status, reason, checks = c.verdict, "unverified", error or "verifier gave no result", []
    else:
        checks = [chk.model_dump() for chk in v.checks]
        final, reason = v.final_verdict, v.reason.strip()
        if v.code and v.code != c.code:
            notes.append(f"verifier answered for code {v.code}; applied to {c.code}")
        if RANK[final] < RANK[c.verdict]:
            notes.append(f"upgrade to {final} ignored (verifier may only confirm or downgrade)")
            final = c.verdict
        if v.action == "downgrade" and final == c.verdict and RANK[c.verdict] < 2:
            notes.append("verifier said downgrade but kept the same verdict; lowered one step")
            final = "MAYBE" if c.verdict == "DO_IT" else "SKIP"
        status = "downgraded" if RANK[final] > RANK[c.verdict] else "confirmed"
    if _deadline_passed(c.deadline_utc, now) and final != "SKIP":
        notes.append(f"deadline {c.deadline_utc} UTC has passed (checked in Python)")
        final, status = "SKIP", "downgraded"
        reason = (reason + " " if reason and v is not None else "") + "Deadline already passed."
    return VerificationRecord(c.code, c.title, c.verdict, final, status, reason, checks,
                              error, session_id, notes)


def _short(code: str) -> str:
    """Session-safe short id: 'c453734d' for Binance, 'okx-okx-to-s' / 'bitget-12560603' for others."""
    ex, _, rest = code.rpartition(":")
    rest = re.sub(r"[^a-z0-9]+", "-", rest.lower())[:8]
    return f"{ex}-{rest}" if ex else rest


def verify_report(parent: Any, report: ScoutReport, *, session_prefix: str,
                  timeout_seconds: float = 120, max_verify: int = 5,
                  now: datetime | None = None,
                  make_child: Callable[..., Any] | None = None) -> list[VerificationRecord]:
    """Run one verifier subagent per DO_IT / MAYBE campaign (at most `max_verify`).

    Errors from one child (ProviderError, TurnTimeoutError, AgentOutputValidationError)
    leave that campaign "unverified" with its original verdict; they never fail the brief.
    """
    now = now or datetime.now(timezone.utc)
    make_child = make_child or subagent
    targets = sorted((c for c in report.campaigns if c.verdict in ("DO_IT", "MAYBE")),
                     key=lambda c: RANK[c.verdict])
    records: list[VerificationRecord] = []
    for i, c in enumerate(targets):
        if i >= max_verify:
            records.append(VerificationRecord(c.code, c.title, c.verdict, c.verdict, "unverified",
                                              f"not checked: over --max-verify={max_verify}"))
            continue
        sid = f"{session_prefix}-verify-{_short(c.code)}"
        try:
            child = make_child(parent, name="airdrop_scout_verifier", instructions=VERIFIER_INSTRUCTIONS,
                               tools=[tools.fetch_campaign_details], output_type=Verification,
                               timeout_seconds=int(timeout_seconds))
            result = child.run(build_verify_message(c, now), session_id=sid, timeout_seconds=timeout_seconds)
            records.append(reconcile(c, result.output, now=now, session_id=sid))
        except ProviderError as exc:
            records.append(reconcile(c, None, now=now, session_id=sid,
                                     error=f"ProviderError {exc.code}: {exc.message}"[:300]))
        except TurnTimeoutError as exc:
            records.append(reconcile(c, None, now=now, session_id=sid, error=f"TurnTimeoutError: {exc}"[:300]))
        except AgentOutputValidationError as exc:
            records.append(reconcile(c, None, now=now, session_id=sid,
                                     error="verifier reply did not validate: " + (exc.raw_text or "")[:200]))
    return records


def apply_verifications(report: ScoutReport, records: list[VerificationRecord]) -> ScoutReport:
    """Copy of the report with each campaign's verdict replaced by the verified one."""
    by_code = {r.code: r for r in records}
    campaigns = []
    for c in report.campaigns:
        r = by_code.get(c.code)
        campaigns.append(c.model_copy(update={"verdict": r.final_verdict}) if r else c)
    return report.model_copy(update={"campaigns": campaigns})


def records_json(records: list[VerificationRecord]) -> str:
    return json.dumps([r.to_dict() for r in records], indent=2)


def _verify_marker_in(request_body: dict) -> bool:
    """Test helper: does an OpenAI-style request belong to a verifier run?"""
    return any(m.get("role") == "user" and "VERIFY CAMPAIGN " in str(m.get("content") or "")
               for m in request_body.get("messages", []))
