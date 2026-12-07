"""--dry-run: exercise every tool against the live exchange feeds with NO model call.

Produces a rule-based ScoutReport (keyword + eligibility-line heuristics) so
the brief pipeline can be checked end to end. This is a baseline, not the
agent's judgement."""
from __future__ import annotations

import re

from . import region, tools
from .models import CampaignVerdict, ScoutReport

_VOLUME = re.compile(r"trading volume|trade at least|futures|net deposit|deposit at least|cumulative .*volume", re.I)


def heuristic_verdict(item: dict, detail: dict | None) -> CampaignVerdict:
    hint = item["keyword_hint"]
    text = "\n".join((detail or {}).get("text_chunks", []))
    elig = " ".join((detail or {}).get("eligibility_lines", []))
    needs_volume = hint == "PAID" or bool(_VOLUME.search(text))
    # Global mode (no SCOUT_COUNTRY): region never decides a SKIP. With a country set, an
    # eligibility line naming it counts as an exclusion (heuristic; the agent reads it properly).
    c = region.country()
    if c and detail and detail.get("mentions_country") and region.mentions(elig):
        access = "excluded"
    else:
        access = "unclear"
    times = (detail or {}).get("times") or []
    deadline = max((t["utc"] for t in times), default="")
    if needs_volume or access == "excluded":
        verdict, reason = "SKIP", ("Needs trading/deposits (heuristic)." if not c else
                                   f"Needs trading/deposits or excludes {c} (heuristic).")
    elif hint in ("FREE", "CHEAP"):
        verdict, reason = "MAYBE", f"Title looks {hint.lower()}; needs the agent to confirm (heuristic)."
    else:
        verdict, reason = "SKIP", "No free/cheap signal in title (heuristic)."
    return CampaignVerdict(
        code=item["code"], exchange=item.get("exchange", "binance"), title=item["title"], url=item["url"], verdict=verdict,
        est_cost_usd=0.0 if hint == "FREE" else None, needs_trading_volume=needs_volume,
        region=access, steps=[], reward="", deadline_utc=deadline,
        red_flags=["dry-run: not reviewed by a model"], reason=reason,
    )


def dry_run(days: int = 2, max_details: int = 5, include_seen: bool = False) -> tuple[ScoutReport, list[str], dict]:
    campaigns, offset, errors, counts = [], 0, [], {}
    tools.FEED_LOG.reset()
    while offset is not None:
        page = tools.list_recent_campaigns(days=days, offset=offset)
        campaigns += page["campaigns"]
        errors = page["errors"]
        counts = page.get("per_exchange", counts)
        offset = page["next_offset"]
    items = [c for c in campaigns if include_seen or not c["seen"]]
    verdicts, fetched = [], 0
    for it in items:
        detail = None
        if it["keyword_hint"] != "PAID" and fetched < max_details:
            detail = tools.fetch_campaign_details(it["code"])
            fetched += 1
            if "error" in detail:
                detail = None
        verdicts.append(heuristic_verdict(it, detail))
    report = ScoutReport(
        summary=f"DRY RUN (no model): {len(items)} campaign(s) in the last {days} day(s); "
                f"{fetched} announcement(s) fetched. Verdicts below are keyword heuristics only.",
        campaigns=verdicts,
    )
    return report, errors, {"listed": len(campaigns), "fetched": fetched, "per_exchange": counts,
                            **tools.FEED_LOG.as_dict()}
