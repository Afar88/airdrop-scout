"""Verifier subagent: offline tests.

Unit tests drive verifier.reconcile / verify_report with fake children; the
integration tests run the real openminion.subagent on the real runtime against
the scripted local OpenAI-compatible server (no key, no network)."""
from datetime import datetime, timezone

import pytest

from airdrop_scout.models import CampaignVerdict, ScoutReport, Verification
from airdrop_scout import verifier as V
import test_agent_mock

mock_env = test_agent_mock.mock_env  # re-exported pytest fixture (used by the integration tests below)

NOW = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)
CODE = "a" * 32


def camp(verdict="DO_IT", deadline="2026-12-07 00:00", code=CODE):
    return CampaignVerdict(code=code, title="Quiz", url="https://x/" + code, verdict=verdict,
                           est_cost_usd=0, needs_trading_volume=False, region="available",
                           deadline_utc=deadline, reason="fits")


def ver(final, action="confirm", code=CODE):
    return Verification(code=code, action=action, final_verdict=final, reason="r")


def test_reconcile_confirm_and_downgrade():
    r = V.reconcile(camp(), ver("DO_IT"), now=NOW)
    assert (r.final_verdict, r.status) == ("DO_IT", "confirmed")
    r = V.reconcile(camp(), ver("SKIP", "downgrade"), now=NOW)
    assert (r.final_verdict, r.status) == ("SKIP", "downgraded")


def test_reconcile_never_upgrades():
    r = V.reconcile(camp("MAYBE"), ver("DO_IT"), now=NOW)
    assert (r.final_verdict, r.status) == ("MAYBE", "confirmed") and "upgrade" in r.notes[0]


def test_reconcile_downgrade_action_without_lower_verdict_lowers_one_step():
    r = V.reconcile(camp("DO_IT"), ver("DO_IT", "downgrade"), now=NOW)
    assert (r.final_verdict, r.status) == ("MAYBE", "downgraded")


def test_reconcile_deadline_passed_is_checked_in_python():
    r = V.reconcile(camp(deadline="2026-11-30 23:59"), ver("DO_IT"), now=NOW)
    assert (r.final_verdict, r.status) == ("SKIP", "downgraded") and "Deadline" in r.reason


def test_reconcile_unverified_keeps_verdict():
    r = V.reconcile(camp("MAYBE"), None, now=NOW, error="boom")
    assert (r.final_verdict, r.status, r.error) == ("MAYBE", "unverified", "boom")


class _Res:
    def __init__(self, out):
        self.output = out


class _Child:
    def __init__(self, out=None, exc=None):
        self.out, self.exc, self.calls = out, exc, []

    def run(self, msg, **kw):
        self.calls.append((msg, kw))
        if self.exc:
            raise self.exc
        return _Res(self.out)


def test_verify_report_targets_only_do_it_and_maybe_and_respects_max():
    report = ScoutReport(summary="s", campaigns=[camp("SKIP", code="s" * 32), camp("MAYBE", code="m" * 32),
                                                 camp("DO_IT", code="d" * 32)])
    made = []

    def make_child(parent, **kw):
        made.append(kw)
        return _Child(ver("DO_IT", code="d" * 32))

    recs = V.verify_report(object(), report, session_prefix="s", max_verify=1, now=NOW, make_child=make_child)
    assert [r.code[0] for r in recs] == ["d", "m"]           # DO_IT first, SKIP never
    assert recs[1].status == "unverified" and "max-verify" in recs[1].reason
    assert made[0]["output_type"] is Verification
    from airdrop_scout import tools
    assert made[0]["tools"] == [tools.fetch_campaign_details]


def test_verify_report_provider_error_leaves_campaign_unverified():
    from openminion import ProviderError
    report = ScoutReport(summary="s", campaigns=[camp("DO_IT")])
    err = ProviderError("bad key", code="AUTH_ERROR")
    recs = V.verify_report(object(), report, session_prefix="s", now=NOW,
                           make_child=lambda p, **kw: _Child(exc=err))
    assert recs[0].status == "unverified" and "ProviderError" in recs[0].error


def test_apply_verifications_and_brief_shows_verifier():
    from airdrop_scout.brief import render
    report = ScoutReport(summary="s", campaigns=[camp("DO_IT")])
    rec = V.reconcile(report.campaigns[0], ver("MAYBE", "downgrade"), now=NOW)
    out = V.apply_verifications(report, [rec])
    assert out.campaigns[0].verdict == "MAYBE" and report.campaigns[0].verdict == "DO_IT"
    md = render(out, verifications=[rec], verify_enabled=True, now=NOW)
    assert "🟡 MAYBE" in md and "**Verifier:** ⬇️ downgraded from DO IT" in md
    assert "1 downgraded" in md


# --- integration: real openminion.subagent against the scripted server ---------

@pytest.mark.integration
@pytest.mark.parametrize("mode,expect", [("confirm", "confirmed"), ("downgrade", "downgraded"),
                                         ("upgrade", "confirmed"), ("bad_json", "unverified")])
def test_subagent_verifier_end_to_end(mock_env, tmp_path, monkeypatch, mode, expect):
    import test_agent_mock as tam
    from airdrop_scout.agent import run_scout
    orig = tam.honest_final

    def first_is_maybe(msgs):  # the scripted scout calls the first listed campaign MAYBE
        out = orig(msgs)
        if out["campaigns"]:
            out["campaigns"][0]["verdict"] = "MAYBE"
            out["campaigns"][0]["deadline_utc"] = ""
        return out
    monkeypatch.setattr(tam, "honest_final", first_is_maybe)
    llm, _, choice = mock_env(verify_mode=mode)
    res = run_scout(choice, config_dir=tmp_path / ".openminion", days=2, timeout_seconds=60,
                    session_id="vt", verify_timeout_seconds=60, max_verify=1)
    assert res.ok, res.error
    maybes = [c for c in res.report.campaigns if c.verdict == "MAYBE"]
    assert maybes, "fixture should give at least one MAYBE to verify"
    assert len(res.verifications) == len(maybes)
    first = res.verifications[0]
    assert first.status == expect, first
    assert first.session_id.startswith("vt-verify-")
    assert llm.verify_calls and llm.verify_calls[0] == first.code   # child fetched the announcement
    # the child got only fetch_campaign_details, not the scout's other tools
    vreqs = [r for r in llm.requests if V._verify_marker_in(r)]
    names = {t["function"]["name"] for r in vreqs for t in (r.get("tools") or [])} - {"submit_output"}
    assert names == {"fetch_campaign_details"}
