"""Feed outages must be reported, never shown as a quiet day (agent mode, dry run, JSON, exit code)."""
import json

import pytest

import test_agent_mock

mock_env = test_agent_mock.mock_env  # re-exported pytest fixture


def _block_all_feeds(monkeypatch):
    from airdrop_scout import tools
    monkeypatch.setattr(tools, "OPENER", lambda url: (_ for _ in ()).throw(OSError("network blocked")))
    monkeypatch.delenv("SCOUT_EXCHANGES", raising=False)          # all four exchanges


@pytest.mark.integration
def test_agent_run_total_outage_is_flagged(mock_env, tmp_path, monkeypatch):
    from airdrop_scout.__main__ import EXIT_FEED_OUTAGE, main
    mock_env()
    _block_all_feeds(monkeypatch)
    out = tmp_path / "briefs"
    rc = main(["--days", "2", "--no-verify", "--timeout", "60", "--out", str(out),
               "--env-file", str(tmp_path / "none")])
    assert rc == EXIT_FEED_OUTAGE == 7
    md = (out / "LATEST.md").read_text()
    assert "Nothing new today." not in md
    assert "No sources could be read today (6 error(s))" in md
    assert "> ⚠️ KuCoin: network blocked" in md and md.count("> ⚠️ ") == 6
    data = json.loads(next(p for p in out.glob("*.json") if not p.name.endswith("-verify.json")).read_text())
    assert data["feed_outage"] is True and len(data["feed_errors"]) == 6
    assert set(data["feeds_failed"]) == {"binance", "okx", "bitget", "kucoin"}


@pytest.mark.integration
def test_agent_run_partial_outage_shows_the_error(mock_env, tmp_path):
    # offline_tools: Binance only, and the Airdrop catalog (128) fails while the others answer
    from airdrop_scout.agent import run_scout
    from airdrop_scout.brief import render
    _, _, choice = mock_env()
    res = run_scout(choice, config_dir=tmp_path / ".openminion", days=2, timeout_seconds=60,
                    session_id="partial", verify=False, log=lambda m: None)
    assert res.ok, res.error
    assert res.feed_outage is False and res.feeds_failed == [] and res.feeds_checked == ["binance"]
    assert any(e.startswith("Airdrop:") for e in res.feed_errors)
    md = render(res.report, errors=res.feed_errors, sources=res.feeds_checked, failed_sources=res.feeds_failed)
    assert "> ⚠️ Airdrop:" in md and "No sources could be read" not in md


def test_dry_run_total_outage_exit_code_and_json(offline_tools, tmp_path, monkeypatch):
    from airdrop_scout.__main__ import main
    _block_all_feeds(monkeypatch)
    monkeypatch.setenv("OPENMINION_HOME", str(tmp_path))
    monkeypatch.setenv("OPENMINION_DATA_ROOT", str(tmp_path / ".openminion"))
    rc = main(["--dry-run", "--days", "2", "--no-mark-seen", "--out", str(tmp_path),
               "--env-file", str(tmp_path / "none")])
    assert rc == 7
    md = next(tmp_path.glob("dry-run-*.md")).read_text()
    assert "No sources could be read today (6 error(s))" in md and "Nothing new today." not in md
    data = json.loads(next(tmp_path.glob("dry-run-*.json")).read_text())
    assert data["feed_outage"] is True and len(data["feed_errors"]) == 6


def test_feed_log_merges_pages_and_retries():
    from airdrop_scout.tools import FeedLog
    log = FeedLog()
    log.record(["binance", "okx"], ["OKX: 429"], ["okx"])
    assert log.failed == ["okx"] and not log.outage
    log.record(["okx"], [], [])                      # a later call read OKX fine
    assert log.failed == [] and log.errors == ["OKX: 429"]
    log.reset()
    log.record(["binance"], ["Airdrop: x", "Airdrop: x"], ["binance"])
    assert log.outage and log.errors == ["Airdrop: x"]
