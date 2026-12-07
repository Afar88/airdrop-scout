"""Second-pass verifier: an OpenMinion subagent re-reads each DO_IT / MAYBE
announcement and confirms or downgrades the scout's verdict.

Building block: `openminion.subagent(parent, ...)` (package root, 0.1.22). The
child runs on the parent's runtime (same provider config, no second runtime to
start or close) with its own lineage ids, its own tool allow-list (only
`fetch_campaign_details`), its own typed `output_type=Verification`, its own
timeout, and here also its own session id per campaign, so it reads the
announcement fresh instead of inheriting the scout's conversation.

Two modes (config.verifier_mode, SCOUT_VERIFIER_MODE):
- full: the child calls fetch_campaign_details itself (tool loop, long prompt).
- lite (default on Cortensor Portal): Python fetches the announcement first and trims it to the
  eligibility / rules / reward / time lines (hard cap LITE_EXCERPT_CHARS), and the child gets no
  tools, a short prompt and asks for a small JSON Verification. One model request instead of a
  tool loop, so it can finish inside Portal's ~2-minute gateway limit (WHAT_WE_LEARNED.md, item 20).

The model may only confirm or downgrade. Python enforces that (an "upgrade" is
ignored) and also downgrades to SKIP when the deadline has already passed, so
the time check never depends on the model.
"""
from __future__ import annotations

import json
import os
import re
import time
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


LITE_EXCERPT_CHARS = 600   # = config.LITE_DEFAULT_EXCERPT_CHARS

LITE_INSTRUCTIONS = (
    "You are the Airdrop Scout verifier. You check another agent's verdict on one exchange "
    "campaign, using only the announcement excerpt in the task. You may confirm or downgrade, "
    "never upgrade. Reply with one small JSON object only."
)

LITE_TASK = """VERIFY CAMPAIGN {code}
Now: {now_utc} UTC. User rules: free or under $1 total cost; no trading, deposit, net purchase or staking required for the main reward; {region_rule}. KYC is fine (note it).
Scout verdict: {verdict} ({title}). Scout reason: {reason}

Announcement excerpt (trimmed by code):
<<<
{excerpt}
>>>

Decide: "confirm" keeps {verdict}. "downgrade" lowers it: to SKIP if a hard rule fails (cost >= $1, required trading/deposit{region_hard}, deadline passed), else DO_IT -> MAYBE when something important is unclear.
Answer with JSON only, no prose, no code fences, notes under 100 characters. One check per aspect; each "aspect" is exactly one word from: cost, trading_volume, kyc, region, deadline (never several joined with |):
{{"code":"{code}","action":"confirm|downgrade","final_verdict":"DO_IT|MAYBE|SKIP","reason":"one sentence","checks":[{{"aspect":"cost","ok":true,"note":"short quote"}},{{"aspect":"trading_volume","ok":false,"note":"short quote"}}]}}"""

_LITE_LINE_RE = re.compile(
    r"reward|prize|pool|voucher|bonus|airdrop|claim|eligib|rule|term|requir|must|only|period|"
    r"deadline|\bend|\bstart|\(utc|kyc|identity|verif|deposit|trad|volume|invite|refer|"
    r"register|sign ?up|task|complete|restrict|region|countr|jurisdiction|exclud|minimum|"
    r"\bmin\.?\b|hold|stake|staking|subscribe|purchase|buy|fee|cost|free|\$|usd",
    re.I)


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
    mode: str = ""      # full | lite
    seconds: float = 0.0  # wall time of this campaign's check (fetch + model)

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


def trim_announcement(detail: dict, cap: int = LITE_EXCERPT_CHARS) -> str:
    """The lines of a fetch_campaign_details result that matter for the rules, at most `cap` chars:
    the title, the opening line, every (UTC) time, the eligibility lines and any line about
    rewards, rules, costs, deposits, trading, KYC, regions or dates. Order kept, duplicates dropped,
    each line cut at 300 chars."""
    text = "\n".join(detail.get("text_chunks") or [])
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    picked: list[str] = []

    def add(line: str) -> None:
        line = re.sub(r"\s+", " ", line).strip()[:300]
        if line and line not in picked:
            picked.append(line)

    if detail.get("title"):
        add("Title: " + str(detail["title"]))
    if lines:
        add(lines[0])
    times = detail.get("times") or []
    if times:
        add("Times (UTC): " + ", ".join(t.get("utc", "") for t in times[:8]))
    for ln in detail.get("eligibility_lines") or []:
        add(ln)
    for ln in lines[1:]:
        if _LITE_LINE_RE.search(ln):
            add(ln)
    out, total = [], 0
    for ln in picked:
        if total + len(ln) + 1 > cap:
            break
        out.append(ln)
        total += len(ln) + 1
    return "\n".join(out)


def build_lite_message(c: CampaignVerdict, excerpt: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    country = region.country()
    return LITE_TASK.format(
        code=c.code, now_utc=now.strftime("%Y-%m-%d %H:%M"), verdict=c.verdict,
        title=c.title[:160], reason=c.reason[:240], excerpt=excerpt,
        region_rule=(f"must be open to {country}" if country else "global: note region limits only"),
        region_hard=f", {country} excluded" if country else "",
    )


def _default_fetch(code: str) -> dict:
    return tools.fetch_campaign_details(url_or_code=code)


def parse_json_reply(text: str) -> dict:
    """The first JSON object in a model reply (code fences and prose around it are dropped)."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in reply")
    return json.loads(t[start:end + 1])


class DirectLiteChild:
    """Fallback transport for the lite verifier (SCOUT_LITE_TRANSPORT=direct): one plain
    OpenAI-compatible /chat/completions request with no tools and no OpenMinion runtime, for
    gateways where even the SDK's tool-less turn is too slow (WHAT_WE_LEARNED.md, item 20).
    Same make_child/run shape as openminion.subagent, same errors, same Verification output;
    the record says it did not go through OpenMinion."""

    def __init__(self, *, base_url: str, api_key: str, model: str, timeout: float, max_tokens: int,
                 instructions: str = LITE_INSTRUCTIONS, opener: Callable[..., Any] | None = None):
        self.base_url, self.api_key, self.model = base_url.rstrip("/"), api_key, model
        self.timeout, self.max_tokens, self.instructions = timeout, max_tokens, instructions
        self.opener = opener

    def run(self, message: str, session_id: str | None = None, timeout_seconds: float | None = None):
        import http.client
        import socket
        import urllib.error
        import urllib.request
        effort = (os.environ.get("SCOUT_LITE_REASONING") or "low").strip().lower()   # "off" disables
        system = self.instructions
        body = {"model": self.model, "temperature": 0, "max_tokens": self.max_tokens}
        if effort in ("low", "medium", "high"):
            # gpt-oss models read their reasoning budget from the system prompt; OpenAI-style
            # servers also take reasoning_effort. Low effort keeps slow gateways under their cutoff.
            system = f"Reasoning: {effort}\n\n" + system
            body["reasoning_effort"] = effort
        body["messages"] = [{"role": "system", "content": system},
                            {"role": "user", "content": message}]
        timeout = min(self.timeout, timeout_seconds or self.timeout)
        try:
            req = urllib.request.Request(self.base_url + "/chat/completions", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json",
                                                  "Authorization": "Bearer " + self.api_key})
        except ValueError as exc:   # malformed base URL, e.g. CORTENSOR_BASE_URL="not a url"
            raise ProviderError(f"bad base URL {self.base_url!r}: {exc}"[:300], code="PROVIDER_ERROR") from exc
        try:
            raw = (self.opener or urllib.request.urlopen)(req, timeout=timeout).read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            code = "TIMEOUT" if exc.code in (408, 504) else "PROVIDER_ERROR"
            raise ProviderError(f"HTTP {exc.code}: {detail}", code=code) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ProviderError(f"client timeout after {timeout:.0f} s", code="TIMEOUT") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"request failed: {exc.reason}", code="PROVIDER_ERROR") from exc
        except (OSError, http.client.HTTPException) as exc:   # connection reset, bad status line, ...
            raise ProviderError(f"request failed: {type(exc).__name__}: {exc}"[:300], code="PROVIDER_ERROR") from exc
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ProviderError(f"non-JSON response: {raw[:200]!r}", code="PROVIDER_ERROR") from exc
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        try:
            output = Verification.model_validate(parse_json_reply(text))
        except Exception as exc:  # noqa: BLE001 - any parse/validation failure is a bad reply
            usage = data.get("usage") or {}
            raise AgentOutputValidationError(
                f"direct reply did not validate (finish_reason={choice.get('finish_reason')}, "
                f"completion_tokens={usage.get('completion_tokens')}, content_chars={len(text)})",
                raw_text=text) from exc
        return type("DirectResult", (), {"output": output, "text": text, "usage": data.get("usage")})()


def direct_child_factory(**kwargs) -> Callable[..., DirectLiteChild]:
    """make_child for verify_report that ignores the parent and returns a DirectLiteChild."""
    return lambda parent, **_ignored: DirectLiteChild(**kwargs)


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
                  make_child: Callable[..., Any] | None = None,
                  mode: str = "full",
                  fetch: Callable[[str], dict] | None = None) -> list[VerificationRecord]:
    """Run one verifier subagent per DO_IT / MAYBE campaign (at most `max_verify`).

    mode="lite": `fetch` (default: tools.fetch_campaign_details called from Python) reads the
    announcement first; a fetch error leaves the campaign unverified without calling the model.
    The child then runs with tools=[] on a short prompt holding the trimmed excerpt.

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
        t0 = time.monotonic()
        try:
            if mode == "lite":
                detail = (fetch or _default_fetch)(c.code)
                if not isinstance(detail, dict) or detail.get("error"):
                    err = (detail or {}).get("error") if isinstance(detail, dict) else "no detail"
                    rec = reconcile(c, None, now=now, session_id=sid,
                                    error=f"announcement fetch failed: {err}"[:300])
                    rec.mode, rec.seconds = mode, round(time.monotonic() - t0, 1)
                    records.append(rec)
                    continue
                child = make_child(parent, name="airdrop_scout_verifier", instructions=LITE_INSTRUCTIONS,
                                   tools=[], output_type=Verification, timeout_seconds=int(timeout_seconds))
                from .config import lite_excerpt_chars
                message = build_lite_message(c, trim_announcement(detail, cap=lite_excerpt_chars()), now)
            else:
                child = make_child(parent, name="airdrop_scout_verifier", instructions=VERIFIER_INSTRUCTIONS,
                                   tools=[tools.fetch_campaign_details], output_type=Verification,
                                   timeout_seconds=int(timeout_seconds))
                message = build_verify_message(c, now)
            result = child.run(message, session_id=sid, timeout_seconds=timeout_seconds)
            rec = reconcile(c, result.output, now=now, session_id=sid)
        except ProviderError as exc:
            rec = reconcile(c, None, now=now, session_id=sid,
                            error=f"ProviderError {exc.code}: {exc.message}"[:300])
        except TurnTimeoutError as exc:
            rec = reconcile(c, None, now=now, session_id=sid, error=f"TurnTimeoutError: {exc}"[:300])
        except AgentOutputValidationError as exc:
            why = str(exc) if str(exc).startswith("direct reply") else ""
            rec = reconcile(c, None, now=now, session_id=sid,
                            error="verifier reply did not validate: " + (f"{why}; raw=" if why else "")
                                  + (exc.raw_text or "")[:200])
        rec.mode, rec.seconds = mode, round(time.monotonic() - t0, 1)
        records.append(rec)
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
