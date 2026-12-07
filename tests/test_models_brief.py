from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from airdrop_scout.brief import render
from airdrop_scout.models import ScoutReport, schema_hint

SAMPLE = {
    "summary": "One cheap campaign worth doing.",
    "campaigns": [
        {"code": "a" * 32, "title": "Trade to win", "url": "https://x/a", "verdict": "SKIP",
         "est_cost_usd": None, "needs_trading_volume": True, "region": "unclear",
         "reason": "Needs trading volume."},
        {"code": "b" * 32, "title": "Hold RLUSD", "url": "https://x/b", "verdict": "DO_IT",
         "est_cost_usd": 0.01, "needs_trading_volume": False, "region": "available",
         "steps": ["Hold 0.01 RLUSD in Spot"], "reward": "600,000 XRP pool",
         "deadline_utc": "2026-11-20 00:00", "red_flags": ["weekly APR set by Binance"],
         "reason": "Only 0.01 RLUSD needed."},
    ],
}


def test_report_validates_from_json():
    import json
    r = ScoutReport.model_validate_json(json.dumps(SAMPLE))
    assert r.campaigns[1].verdict == "DO_IT"


def test_report_rejects_bad_verdict():
    bad = {**SAMPLE, "campaigns": [{**SAMPLE["campaigns"][0], "verdict": "YOLO"}]}
    with pytest.raises(ValidationError):
        ScoutReport.model_validate(bad)


def test_schema_hint_is_compact_json():
    s = schema_hint()
    assert '"verdict"' in s and "\n" not in s


def test_render_brief_wat_and_sections():
    md = render(ScoutReport.model_validate(SAMPLE), provider="mock",
                now=datetime(2026, 10, 23, 21, 0, tzinfo=timezone.utc))
    assert "_Generated 2026-10-23 22:00 WAT · model: mock · country rule: global_" in md
    assert "**Deadline:** 2026-11-20 01:00 WAT" in md
    assert md.index("DO IT") < md.index("## Skipped")
    assert "Trade to win" in md.split("## Skipped")[1]
    assert "1. Hold 0.01 RLUSD in Spot" in md


def test_render_empty():
    md = render(ScoutReport(summary="Quiet day.", campaigns=[]))
    assert "Nothing new today." in md


def test_render_total_outage_is_not_a_quiet_day():
    errs = ["Latest Activities: blocked", "Airdrop: blocked", "New Listings: blocked",
            "OKX: blocked", "Bitget: blocked", "KuCoin: blocked"]
    md = render(ScoutReport(summary="0 campaigns reviewed.", campaigns=[]), errors=errs,
                sources=["binance", "okx", "bitget", "kucoin"],
                failed_sources=["binance", "okx", "bitget", "kucoin"])
    assert "Nothing new today." not in md
    assert "No sources could be read today (6 error(s))" in md
    assert md.count("> ⚠️ ") == 6 and "> ⚠️ KuCoin: blocked" in md


def test_render_partial_outage_names_the_missing_exchange():
    md = render(ScoutReport(summary="Quiet day.", campaigns=[]), errors=["KuCoin: timed out"],
                sources=["binance", "okx", "bitget", "kucoin"], failed_sources=["kucoin"])
    assert "Nothing new today." in md and "No sources could be read" not in md
    assert "_Could not read: KuCoin" in md


def test_render_verifier_footer_splits_confirmed_downgraded_unverified():
    from types import SimpleNamespace as NS
    rep = ScoutReport.model_validate(SAMPLE)
    codes = [c.code for c in rep.campaigns]
    vs = [NS(code=codes[0], status="unverified", original_verdict="DO_IT", final_verdict="DO_IT",
             provider="", reason="", error="ProviderError")]
    md = render(rep, verifications=vs, verify_enabled=True)
    assert "1 DO IT / MAYBE campaign(s) sent to a second OpenMinion agent: " \
           "0 confirmed, 0 downgraded, 1 unverified." in md
