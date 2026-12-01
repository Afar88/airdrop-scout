"""OKX and Bitget feeds, offline, from responses saved on 2026-12-01 ~15:09 UTC
(tests/fixtures/okx_*.json|html, bitget_*.json|html). No network."""
import json
from pathlib import Path

import pytest

from airdrop_scout import bitget_feed as bg, feeds, okx_feed as okx
from airdrop_scout.html_text import block_text
from conftest import fake_opener as binance_opener

FIX = Path(__file__).resolve().parent / "fixtures"
NOW = 1796137750.0          # Bitget requestTime of the saved list (2026-12-01 15:09 UTC)
OKX_NOW = 1792800000.0      # ~1 day after the newest item in the saved OKX (US-site) list


def js(name):
    return json.loads((FIX / name).read_text())


def html(name):
    return (FIX / name).read_text()


def opener(url):
    if "api.bitget.com" in url:
        return js("bitget_list_p2.json" if "cursor=" in url else "bitget_list_p1.json")
    if "okx.com/api/v5/support/announcements" in url:
        return js("okx_list_p1.json")
    return binance_opener(url)


def html_opener(url):
    if "bitget.com" in url:
        return html("bitget_detail.html")
    if "okx.com" in url:
        return html("okx_detail.html")
    raise OSError(url)


# --- Bitget -----------------------------------------------------------------

def test_bitget_scan_pages_filters_and_shapes_rows():
    calls = []
    rows, errors = bg.scan(3, opener=lambda u: calls.append(u) or opener(u), now=NOW, pause=0)
    assert errors == []
    assert any("cursor=" in u for u in calls) and all("limit=10" in u for u in calls)
    assert rows and all(r["exchange"] == "bitget" and r["code"].startswith("bitget:") for r in rows)
    kept = {r["catalog"].split("/")[0] for r in rows}
    assert kept <= bg.KEEP_TYPES                           # maintenance / delisting dropped
    assert not any(r["catalog"].endswith("/copy_trading") for r in rows)
    assert all(r["url"] == bg.LINK.format(r["code"].split(":")[1]) for r in rows)
    assert len({r["code"] for r in rows}) == len(rows)


def test_bitget_scan_reports_api_error_instead_of_raising():
    rows, errors = bg.scan(3, opener=lambda u: {"code": "40017", "msg": "Parameter error"}, now=NOW, pause=0)
    assert rows == [] and "40017" in errors[0]


def test_bitget_detail_from_server_rendered_page():
    d = bg.fetch_detail("https://www.bitget.com/en/support/articles/12560603902035", html_opener=html_opener)
    assert d["code"] == "bitget:12560603902035" and d["exchange"] == "bitget"
    assert d["title"].startswith("[Important] Bitget Announcement on Cash Dividend")
    assert "Dividend Information" in d["text"] and "<div" not in d["text"]
    assert d["published_utc"].startswith("2026-")
    assert bg.extract_id("bitget:12560603902035") == "12560603902035"
    with pytest.raises(ValueError):
        bg.extract_id("https://www.bitget.com/en")


# --- OKX --------------------------------------------------------------------

def test_okx_scan_rows_and_us_site_warning():
    rows, errors = okx.scan(30, opener=opener, now=OKX_NOW, pause=0)
    assert rows and all(r["exchange"] == "okx" and r["code"].startswith("okx:") for r in rows)
    assert not any(r["catalog"] in okx.DROP_TYPES for r in rows)
    assert any("OKX US site" in e for e in errors)   # saved from a US IP: flagged, not hidden


def test_okx_rate_limit_is_an_error_not_a_crash():
    rows, errors = okx.scan(3, opener=lambda u: {"msg": "Too Many Requests", "code": "50011"}, now=OKX_NOW, pause=0)
    assert rows == [] and "50011" in errors[0]


def test_okx_detail_from_article_tag():
    d = okx.fetch_detail("https://www.okx.com/en-us/help/2026", html_opener=html_opener)
    assert (d["code"], d["title"]) == ("okx:2026", "2026 Year-End Gift Announcement")
    assert "Eligibility assessment period" in d["text"]
    assert okx.extract_slug("okx:2026")[0] == "2026"
    with pytest.raises(ValueError):
        okx.extract_slug("okx:../etc")


# --- across exchanges ---------------------------------------------------------

def test_exchange_routing():
    assert feeds.exchange_of("c453734d8dcc42d9af49c8f0627d67f7") == "binance"
    assert feeds.exchange_of("https://www.binance.com/en/support/announcement/detail/x") == "binance"
    assert feeds.exchange_of("okx:some-slug") == "okx"
    assert feeds.exchange_of("https://www.okx.com/help/x") == "okx"
    assert feeds.exchange_of("bitget:123456789") == "bitget"
    assert feeds.enabled({}) == ["binance", "okx", "bitget", "kucoin"]
    assert feeds.enabled({"SCOUT_EXCHANGES": "bitget, binance"}) == ["bitget", "binance"]
    with pytest.raises(ValueError):
        feeds.enabled({"SCOUT_EXCHANGES": "bybit"})


@pytest.fixture
def all_exchanges(offline_tools, monkeypatch):
    from airdrop_scout import tools
    monkeypatch.setenv("SCOUT_EXCHANGES", "binance,okx,bitget")
    monkeypatch.setattr(tools, "OPENER", opener)
    monkeypatch.setattr(tools, "HTML_OPENER", html_opener)
    for mod, now in ((bg, NOW), (okx, OKX_NOW)):
        real = mod.scan
        monkeypatch.setattr(mod, "scan", lambda days, opener=None, now=None, _r=real, _n=now:
                            _r(14, opener=opener, now=_n, pause=0))
    return tools


def test_list_recent_campaigns_across_exchanges_and_seen_keys(all_exchanges):
    t = all_exchanges
    out = t.list_recent_campaigns(days=2)
    assert set(out["per_exchange"]) == {"binance", "okx", "bitget"}
    assert all(v > 0 for v in out["per_exchange"].values()), out["per_exchange"]
    assert out["total"] == sum(out["per_exchange"].values())
    assert len(out["campaigns"]) <= 15 and len(out) <= 16
    every = []
    off = 0
    while off is not None:
        page = t.list_recent_campaigns(days=2, offset=off)
        every += page["campaigns"]
        off = page["next_offset"]
    by_ex = {c["exchange"] for c in every}
    assert by_ex == {"binance", "okx", "bitget"}
    # seen keys: Binance stays the bare code (old seen.json compatible), others are exchange:id
    bn = next(c for c in every if c["exchange"] == "binance")
    ok = next(c for c in every if c["exchange"] == "okx")
    t.SEEN.path.write_text(json.dumps([bn["code"]]))           # an old, Binance-only seen.json
    t.mark_seen(code=ok["code"])
    assert json.loads(t.SEEN.path.read_text()) == [bn["code"], ok["code"]]
    again = {c["code"]: c["seen"] for c in t.list_recent_campaigns(days=2, exchange="okx")["campaigns"]}
    assert again[ok["code"]] is True
    assert all(c["exchange"] == "bitget" for c in t.list_recent_campaigns(days=2, exchange="bitget")["campaigns"])
    assert "error" in t.list_recent_campaigns(days=2, exchange="bybit")


def test_fetch_campaign_details_routes_by_code(all_exchanges):
    t = all_exchanges
    d = t.fetch_campaign_details(url_or_code="bitget:12560603902035")
    assert d["exchange"] == "bitget" and d["text_chunks"]
    # Bitget writes "(UTC+8)" style times; a "2026-12-04 09:00:00" in a table has no zone and is not guessed
    o = t.fetch_campaign_details(url_or_code="okx:2026")
    assert o["exchange"] == "okx" and any("Eligibility" in c for c in o["text_chunks"])
    b = t.fetch_campaign_details(url_or_code="c453734d8dcc42d9af49c8f0627d67f7")
    assert b["exchange"] == "binance"


def test_fetch_campaign_details_network_error_is_returned(all_exchanges, monkeypatch):
    t = all_exchanges
    monkeypatch.setattr(t, "HTML_OPENER", lambda u: (_ for _ in ()).throw(OSError("403 Forbidden")))
    d = t.fetch_campaign_details(url_or_code="okx:2026")
    assert "error" in d and "403" in d["error"]


def test_dry_run_counts_per_exchange(all_exchanges):
    from airdrop_scout.dryrun import dry_run
    report, errors, info = dry_run(2, max_details=3)
    assert set(info["per_exchange"]) == {"binance", "okx", "bitget"}
    assert {c.exchange for c in report.campaigns} == {"binance", "okx", "bitget"}
    from airdrop_scout.brief import render
    md = render(report, provider="none (dry-run)")
    assert "_Campaigns by exchange: Binance" in md and "[Bitget] [" in md


def test_utc_offset_times_are_converted():
    from airdrop_scout.timeutil import find_utc_times
    assert find_utc_times("Ends 2026-12-04 09:00 (UTC+8).") == [{"utc": "2026-12-04 01:00",
                                                                 "wat": "2026-12-04 02:00 WAT"}]
    assert find_utc_times("2026-11-20 00:00 (UTC)")[0]["utc"] == "2026-11-20 00:00"


def test_block_text_handles_nested_and_tables():
    page = ('<html><nav>menu</nav><article><h1>T</h1><script>x()</script><p>a&amp;b</p>'
            '<table><tr><td>k</td><td>v</td></tr></table><br>end</article><p>after</p></html>')
    assert block_text(page, tag="article") == "T\na&b\nk | v |\nend"


def test_cli_dry_run_writes_json_for_telegram(all_exchanges, tmp_path, monkeypatch):
    import json as _j
    from airdrop_scout.__main__ import main
    monkeypatch.setenv("OPENMINION_HOME", str(tmp_path))
    monkeypatch.setenv("OPENMINION_DATA_ROOT", str(tmp_path / ".openminion"))
    assert main(["--dry-run", "--days", "2", "--no-mark-seen", "--out", str(tmp_path),
                 "--env-file", str(tmp_path / "none")]) == 0
    data = _j.loads(next(tmp_path.glob("dry-run-*.json")).read_text())
    assert data["provider"] == "none (dry-run)" and set(data["per_exchange"]) == {"binance", "okx", "bitget"}
