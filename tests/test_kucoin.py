"""KuCoin feed, offline, from responses saved on 2026-12-01 ~15:40 UTC
(tests/fixtures/kucoin_list_p1.json, kucoin_detail.html). No network."""
import json
from pathlib import Path

import pytest

from airdrop_scout import feeds, kucoin_feed as kc
from conftest import fake_opener as binance_opener

FIX = Path(__file__).resolve().parent / "fixtures"
NOW = 1796137750.0          # 2026-12-01 15:09 UTC, ~2.5 h after the newest saved KuCoin item
GAIB = "kucoin:361772"


def opener(url):
    if "api.kucoin.com" in url:
        return json.loads((FIX / "kucoin_list_p1.json").read_text())
    return binance_opener(url)


def html_opener(url):
    if "kucoin.com/announcement/" in url:
        return (FIX / "kucoin_detail.html").read_text()
    raise OSError(url)


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(kc, "_KNOWN", {})


def test_kucoin_scan_window_shape_and_codes():
    calls = []
    rows, errors = kc.scan(5, opener=lambda u: calls.append(u) or opener(u), now=NOW, pause=0)
    assert errors == []
    assert all("annType=activities" in u and "lang=en_US" in u and "currentPage=1" in u for u in calls)
    assert len(calls) == 1                                  # totalPage 1: no second request
    assert [r["code"] for r in rows] == ["kucoin:351988", "kucoin:361772", "kucoin:361749"]
    assert all(r["exchange"] == "kucoin" and r["url"].startswith("https://www.kucoin.com/announcement/")
               for r in rows)
    assert rows[1]["catalog"] == "latest-announcements/activities"
    assert rows[1]["released_utc"] == "2026-11-27 08:50"
    wide, _ = kc.scan(30, opener=opener, now=NOW, pause=0)
    assert len(wide) == 10 and len({r["code"] for r in wide}) == 10


def test_kucoin_error_is_reported_not_raised():
    rows, errors = kc.scan(3, opener=lambda u: {"code": "429000", "msg": "Too Many Requests"}, now=NOW, pause=0)
    assert rows == [] and errors == ["KuCoin: code 429000: Too Many Requests"]

    def boom(url):
        raise OSError("timed out")
    rows, errors = kc.scan(3, opener=boom, now=NOW, pause=0)
    assert rows == [] and "timed out" in errors[0]


def test_kucoin_detail_by_code_and_by_url():
    d = kc.fetch_detail(GAIB, html_opener=html_opener, opener=opener)   # cache empty: re-reads the list
    assert d["code"] == GAIB and d["exchange"] == "kucoin"
    assert d["title"] == "GAIB (GAIB) Listing Campaign — 2,600,000 GAIB Giveaway"
    assert d["published_utc"] == "2026-11-27 08:50"
    assert "Campaign Period: From 12:00 on November 27, 2026" in d["text"]
    assert "$250 spot trading volume" in d["text"]        # the volume rule the agent must catch
    assert "menu" not in d["text"].splitlines()[0] and "<p" not in d["text"]
    u = kc.fetch_detail("https://www.kucoin.com/announcement/en-gaib-gaib-listing-campaign-2600000-gaib-giveaway?lang=en_US",
                        html_opener=html_opener, opener=opener)
    assert u["code"] == GAIB
    with pytest.raises(LookupError):
        kc.fetch_detail("kucoin:999999", html_opener=html_opener, opener=opener)
    with pytest.raises(ValueError):
        kc.fetch_detail("https://evil.example/announcement/x", html_opener=html_opener, opener=opener)


def test_kucoin_routing_and_default_exchanges():
    assert feeds.exchange_of(GAIB) == "kucoin"
    assert feeds.exchange_of("https://www.kucoin.com/announcement/en-x") == "kucoin"
    assert "kucoin" in feeds.enabled({})
    assert feeds.enabled({"SCOUT_EXCHANGES": "kucoin"}) == ["kucoin"]


@pytest.fixture
def kucoin_tools(offline_tools, monkeypatch):
    from airdrop_scout import tools
    monkeypatch.setenv("SCOUT_EXCHANGES", "binance,kucoin")
    monkeypatch.setattr(tools, "OPENER", opener)
    monkeypatch.setattr(tools, "HTML_OPENER", html_opener)
    real = kc.scan
    monkeypatch.setattr(kc, "scan", lambda days, opener=None, now=None: real(5, opener=opener, now=NOW, pause=0))
    return tools


def test_tools_list_fetch_and_seen_with_kucoin(kucoin_tools):
    t = kucoin_tools
    out = t.list_recent_campaigns(days=2, exchange="kucoin")
    assert out["per_exchange"] == {"kucoin": 3}
    codes = [c["code"] for c in out["campaigns"]]
    assert GAIB in codes
    t.mark_seen(code=GAIB)
    again = {c["code"]: c["seen"] for c in t.list_recent_campaigns(days=2, exchange="kucoin")["campaigns"]}
    assert again[GAIB] is True and again["kucoin:351988"] is False
    d = t.fetch_campaign_details(url_or_code=GAIB)
    assert d["exchange"] == "kucoin" and d["text_chunks"]
    both = t.list_recent_campaigns(days=2)
    assert set(both["per_exchange"]) == {"binance", "kucoin"}


def test_brief_and_telegram_label_kucoin(kucoin_tools):
    from airdrop_scout.brief import EXCHANGE_LABEL
    from airdrop_scout.dryrun import dry_run
    assert EXCHANGE_LABEL["kucoin"] == "KuCoin"
    report, errors, info = dry_run(2, max_details=4)
    assert info["per_exchange"]["kucoin"] == 3
    kc_items = [c for c in report.campaigns if c.exchange == "kucoin"]
    assert kc_items
    gaib = next((c for c in kc_items if c.code == GAIB), None)
    if gaib is not None and gaib.verdict != "SKIP":
        pytest.fail(f"GAIB needs $250 trading volume but dry-run said {gaib.verdict}")
