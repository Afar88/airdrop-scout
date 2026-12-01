"""Country rule (SCOUT_COUNTRY / --country), offline. Default is global: a campaign is
only skipped for region when it excludes the chosen country."""
from datetime import datetime, timezone

import pytest

from airdrop_scout import region
from airdrop_scout.agent import build_message
from airdrop_scout.brief import render
from airdrop_scout.dryrun import heuristic_verdict
from airdrop_scout.models import CampaignVerdict, ScoutReport
from airdrop_scout.tools import eligibility_lines
from airdrop_scout.verifier import build_verify_message

ITEM = {"code": "kucoin:1", "exchange": "kucoin", "title": "Free quiz airdrop", "url": "https://x/1",
        "keyword_hint": "FREE"}
DETAIL_NG_OUT = {"text_chunks": ["Answer the quiz to win 1 USDT.",
                                 "Users in Nigeria, Cuba and Iran are not eligible."],
                 "eligibility_lines": ["Users in Nigeria, Cuba and Iran are not eligible."],
                 "times": []}


def _detail(text_env):
    d = dict(DETAIL_NG_OUT)
    d["mentions_country"] = region.mentions("\n".join(d["text_chunks"]), text_env)
    return d


@pytest.mark.parametrize("raw,want", [(None, ""), ("", ""), ("global", ""), (" Any ", ""),
                                      ("nigeria", "Nigeria"), ("south  africa", "South Africa")])
def test_country_parsing(raw, want):
    env = {} if raw is None else {"SCOUT_COUNTRY": raw}
    assert region.country(env) == want
    assert region.label(env) == (want or "global")


def test_bad_country_is_rejected():
    with pytest.raises(ValueError):
        region.country({"SCOUT_COUNTRY": "Nigeria; rm -rf /"})


def test_default_is_global_everywhere(monkeypatch):
    monkeypatch.delenv("SCOUT_COUNTRY", raising=False)
    msg = build_message(3)
    assert "global" in msg and "Nigeria" not in msg
    assert "never SKIP for region alone" in msg
    # dry-run heuristic: a region exclusion alone does not skip a free campaign in global mode
    v = heuristic_verdict(ITEM, _detail({}))
    assert v.verdict == "MAYBE" and v.region == "unclear"
    md = render(ScoutReport(summary="s", campaigns=[v]))
    assert "country rule: global" in md and "**Region:** unclear" in md
    c = CampaignVerdict(code="kucoin:1", exchange="kucoin", title="t", url="u", verdict="MAYBE",
                        needs_trading_volume=False, region="available", reason="r")
    assert "global mode" in build_verify_message(c, now=datetime(2026, 12, 1, tzinfo=timezone.utc))


def test_nigeria_still_works_when_set(monkeypatch):
    monkeypatch.setenv("SCOUT_COUNTRY", "Nigeria")
    msg = build_message(3)
    assert "lives in Nigeria" in msg and "or Nigeria is excluded" in msg
    v = heuristic_verdict(ITEM, _detail({"SCOUT_COUNTRY": "Nigeria"}))
    assert v.verdict == "SKIP" and v.region == "excluded" and "Nigeria" in v.reason
    md = render(ScoutReport(summary="s", campaigns=[v]))
    assert "country rule: Nigeria" in md
    c = v.model_copy(update={"verdict": "MAYBE"})
    vm = build_verify_message(c, now=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert "is Nigeria or a group containing it restricted?" in vm and "Nigeria excluded" in vm


def test_other_country_not_excluded_by_nigeria_line(monkeypatch):
    monkeypatch.setenv("SCOUT_COUNTRY", "Ghana")
    v = heuristic_verdict(ITEM, _detail({"SCOUT_COUNTRY": "Ghana"}))
    assert v.verdict == "MAYBE" and v.region == "unclear"


def test_eligibility_lines_pick_up_the_chosen_country(monkeypatch):
    text = "Intro\nOpen to Ghana residents only\nHave fun"
    monkeypatch.delenv("SCOUT_COUNTRY", raising=False)
    assert eligibility_lines(text) == []
    monkeypatch.setenv("SCOUT_COUNTRY", "Ghana")
    assert eligibility_lines(text) == ["Open to Ghana residents only"]


def test_old_briefs_with_nigeria_field_still_load():
    old = {"code": "a" * 32, "title": "t", "url": "u", "verdict": "SKIP", "needs_trading_volume": True,
           "nigeria": "excluded", "reason": "r"}
    c = CampaignVerdict.model_validate(old)
    assert c.region == "excluded" and "region" in c.model_dump()


def test_cli_country_flag_sets_env(monkeypatch, tmp_path, offline_tools):
    import os
    from airdrop_scout.__main__ import main
    monkeypatch.setenv("SCOUT_COUNTRY", "")      # main() writes os.environ; monkeypatch restores it
    monkeypatch.setenv("OPENMINION_HOME", str(tmp_path))
    monkeypatch.setenv("OPENMINION_DATA_ROOT", str(tmp_path / ".openminion"))
    assert main(["--dry-run", "--days", "2", "--no-mark-seen", "--country", "Nigeria",
                 "--out", str(tmp_path), "--env-file", str(tmp_path / "none")]) == 0
    assert os.environ["SCOUT_COUNTRY"] == "Nigeria"
    assert "country rule: Nigeria" in next(tmp_path.glob("dry-run-*.md")).read_text()
    assert main(["--dry-run", "--country", "Nigeria; x", "--out", str(tmp_path),
                 "--env-file", str(tmp_path / "none")]) == 1
    assert os.environ["SCOUT_COUNTRY"] == "Nigeria"                  # a bad value is not applied
