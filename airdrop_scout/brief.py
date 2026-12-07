"""Render a ScoutReport into the daily markdown brief (deadlines in WAT)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from . import region
from .models import CampaignVerdict, ScoutReport
from .timeutil import WAT, utc_to_wat

ORDER = {"DO_IT": 0, "MAYBE": 1, "SKIP": 2}
BADGE = {"DO_IT": "🟢 DO IT", "MAYBE": "🟡 MAYBE", "SKIP": "🔴 SKIP"}


def _cost(c: CampaignVerdict) -> str:
    if c.est_cost_usd is None:
        return "unknown"
    return "free" if c.est_cost_usd == 0 else f"~${c.est_cost_usd:g}"


EXCHANGE_LABEL = {"binance": "Binance", "okx": "OKX", "bitget": "Bitget", "kucoin": "KuCoin"}


def _region_label() -> str:
    """The chosen country's name (SCOUT_COUNTRY, e.g. 'Nigeria'), or 'Region' in global mode (default)."""
    return region.country() or "Region"


def _ex(c: CampaignVerdict) -> str:
    """'[OKX] ' prefix for non-Binance items (Binance-only briefs look exactly as before)."""
    ex = getattr(c, "exchange", "binance") or "binance"
    return "" if ex == "binance" else f"[{EXCHANGE_LABEL.get(ex, ex)}] "


def per_exchange(report: ScoutReport) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in report.campaigns:
        out[c.exchange] = out.get(c.exchange, 0) + 1
    return out


_VBADGE = {"confirmed": "✅ confirmed", "downgraded": "⬇️ downgraded", "unverified": "⚠️ not verified"}


def _verifier_line(v) -> str:
    label = BADGE.get(v.original_verdict, v.original_verdict).split(" ", 1)[-1]
    head = _VBADGE.get(v.status, v.status)
    if v.status == "downgraded":
        head += f" from {label}"
    if getattr(v, "provider", ""):
        head += f" by {v.provider}"
    text = v.reason or v.error
    return f"- **Verifier:** {head}" + (f" — {text}" if text else "")


def render(report: ScoutReport, *, provider: str = "", now: datetime | None = None,
           errors: Iterable[str] = (), verifications: Iterable = (),
           verify_enabled: bool = False, attempts: Iterable[dict] = (),
           sources: Iterable[str] = (), failed_sources: Iterable[str] = ()) -> str:
    """`report` should already carry verified verdicts (verifier.apply_verifications);
    `verifications` adds one "Verifier" line per checked campaign. `sources` are the exchanges
    that were checked and `failed_sources` the ones that could not be read (tools.FEED_LOG)."""
    now = now or datetime.now(timezone.utc)
    checked = {v.code: v for v in verifications}
    errors = list(errors)
    sources, failed_sources = list(sources), list(failed_sources)
    outage = bool(sources) and set(sources) <= set(failed_sources)
    lines = [
        "# Airdrop Scout — daily brief",
        "",
        f"_Generated {now.astimezone(WAT).strftime('%Y-%m-%d %H:%M WAT')}"
        + (f" · model: {provider}" if provider else "")
        + f" · country rule: {region.label()}_",
        "",
        report.summary.strip(),
        "",
    ]
    counts = per_exchange(report)
    if set(counts) - {"binance"}:
        lines += ["_Campaigns by exchange: " + ", ".join(
            f"{EXCHANGE_LABEL.get(k, k)} {v}" for k, v in sorted(counts.items())) + "_", ""]
    picks = sorted(report.campaigns, key=lambda c: (ORDER[c.verdict], c.deadline_utc or "9999"))
    for c in picks:
        if c.verdict == "SKIP":
            continue
        wat = utc_to_wat(c.deadline_utc) or "not stated"
        lines += [
            f"## {BADGE[c.verdict]} — {_ex(c)}[{c.title}]({c.url})",
            f"- **Deadline:** {wat}",
            f"- **Cost:** {_cost(c)} · **Trading volume:** {'yes' if c.needs_trading_volume else 'no'} · **{_region_label()}:** {c.region}",
            f"- **Reward:** {c.reward or 'not stated'}",
        ]
        if c.steps:
            lines.append("- **Do this:**")
            lines += [f"  {i}. {s}" for i, s in enumerate(c.steps, 1)]
        if c.red_flags:
            lines.append("- **Red flags:** " + "; ".join(c.red_flags))
        lines.append(f"- _Why:_ {c.reason}")
        if c.code in checked:
            lines.append(_verifier_line(checked[c.code]))
        lines.append("")
    skipped = [c for c in picks if c.verdict == "SKIP"]
    if skipped:
        lines += ["## Skipped", ""]
        for c in skipped:
            extra = ""
            if c.code in checked:
                extra = " " + _verifier_line(checked[c.code]).removeprefix("- ")
            lines.append(f"- {_ex(c)}[{c.title}]({c.url}) — {c.reason}{extra}")
        lines.append("")
    if failed_sources and not outage:
        lines += ["_Could not read: " + ", ".join(EXCHANGE_LABEL.get(n, n) for n in failed_sources)
                  + " (see the warnings below); results from those exchanges are missing._", ""]
    if not report.campaigns:
        if outage:
            lines += [f"**No sources could be read today ({len(errors)} error(s)).** This is a feed "
                      "outage, not a quiet day: campaigns may exist that this brief could not see.", ""]
        else:
            lines += ["Nothing new today.", ""]
    if verify_enabled:
        n = len(checked)
        tally = {k: sum(1 for v in checked.values() if v.status == k)
                 for k in ("confirmed", "downgraded", "unverified")}
        lines += [f"_Verifier: {n} DO IT / MAYBE campaign(s) sent to a second OpenMinion agent: "
                  f"{tally['confirmed']} confirmed, {tally['downgraded']} downgraded, "
                  f"{tally['unverified']} unverified._", ""]
    attempts = list(attempts)
    if len(attempts) > 1:
        tried = "; ".join(f"{a.get('stage')} on {a.get('provider')}: "
                          + ("ok" if a.get("ok") else f"failed (HTTP {a.get('status_code') or '?'})")
                          for a in attempts)
        lines += [f"_Provider fallback used: {tried}._", ""]
    for e in errors:
        lines.append(f"> ⚠️ {e}")
    lines += ["", "_Read-only scout. Not financial advice; always check the official announcement._", ""]
    return "\n".join(lines)
