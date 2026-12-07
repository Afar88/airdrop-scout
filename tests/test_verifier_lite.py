"""Lite verifier mode (SCOUT_VERIFIER_MODE=lite, auto on Cortensor Portal): offline tests.

Python fetches and trims the announcement, the openminion.subagent gets tools=[] and a short
prompt, and its runtime has a client timeout under Portal's ~2-minute gateway limit plus
max_tokens. Unit tests use fake children; the integration tests run the real openminion Agent and
subagent against the scripted local OpenAI-compatible server (no key, no network)."""
import json
from datetime import datetime, timezone

import pytest

from airdrop_scout import verifier as V
from airdrop_scout.config import build_config, choose_provider, verifier_choice, verifier_mode
from airdrop_scout.models import CampaignVerdict, ScoutReport, Verification
from mock_openai import ScriptedLLM, serve
import test_agent_mock as tam
from test_verifier_provider import ENV_KEYS

NOW = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)
CODE = "b" * 32


def camp(verdict="MAYBE", deadline="2026-12-07 00:00", code=CODE):
    return CampaignVerdict(code=code, title="Referral Tournament", url="https://x/" + code, verdict=verdict,
                           est_cost_usd=0, needs_trading_volume=False, region="available",
                           deadline_utc=deadline, reason="free referral contest")


DETAIL = {
    "exchange": "binance", "code": CODE, "title": "December Referral Tournament",
    "text_chunks": ["Binance is excited to launch the December Referral Tournament.\n"
                    "Promotion Period: 2026-12-01 00:00 (UTC) to 2026-12-31 23:59 (UTC)\n"
                    "Some marketing filler about how great the platform is.\n"
                    "Users must complete identity verification (KYC) to be eligible.\n"
                    "Rewards: up to 1,000 USDC in token vouchers per user.\n"
                    "Users from restricted countries are not eligible.\n"
                    + ("Another unrelated paragraph of filler words.\n" * 200)],
    "times": [{"utc": "2026-12-01 00:00", "wat": "x"}, {"utc": "2026-12-31 23:59", "wat": "y"}],
    "eligibility_lines": ["Users must complete identity verification (KYC) to be eligible.",
                          "Users from restricted countries are not eligible."],
}


# ---------------------------------------------------------------- config

def test_verifier_mode_rules():
    assert verifier_mode("cortensor-portal", {}) == "lite"          # auto
    assert verifier_mode("near-ai", {}) == "full"
    assert verifier_mode("openrouter", {"SCOUT_VERIFIER_MODE": "auto"}) == "full"
    assert verifier_mode("near-ai", {"SCOUT_VERIFIER_MODE": "lite"}) == "lite"
    assert verifier_mode("cortensor-portal", {"SCOUT_VERIFIER_MODE": "FULL"}) == "full"
    with pytest.raises(ValueError):
        verifier_mode("near-ai", {"SCOUT_VERIFIER_MODE": "fast"})


def test_lite_config_caps_timeout_and_sets_max_tokens():
    env = {"CORTENSOR_API_KEY": "secret-value", "SCOUT_VERIFIER_PROVIDER": "cortensor-portal"}
    v = verifier_choice(choose_provider({"SCOUT_PROVIDER": "near-ai"}), env)
    full = build_config(v, env=env)["providers"]["openai"]
    assert full["timeout_seconds"] == 480 and "max_tokens" not in full
    lite = build_config(v, env=env, lite=True)
    block = lite["providers"]["openai"]
    assert block["timeout_seconds"] == 118 and block["timeout_seconds"] < 120   # 2026-12-06 passing value
    assert block["max_tokens"] == 3000
    assert "secret-value" not in json.dumps(lite)
    env.update(SCOUT_LITE_TIMEOUT="90", SCOUT_LITE_MAX_TOKENS="800")
    block = build_config(v, env=env, lite=True)["providers"]["openai"]
    assert (block["timeout_seconds"], block["max_tokens"]) == (90, 800)
    env.update(SCOUT_LITE_TIMEOUT="9999", SCOUT_LITE_MAX_TOKENS="nope")
    block = build_config(v, env=env, lite=True)["providers"]["openai"]
    assert (block["timeout_seconds"], block["max_tokens"]) == (480, 3000)   # never above the preset


# ---------------------------------------------------------------- trimming and prompt

def test_trim_keeps_rule_lines_and_caps_length():
    text = V.trim_announcement(DETAIL)
    assert len(text) <= V.LITE_EXCERPT_CHARS
    assert text.startswith("Title: December Referral Tournament")
    assert "Times (UTC): 2026-12-01 00:00, 2026-12-31 23:59" in text
    assert "identity verification (KYC)" in text and "1,000 USDC" in text and "restricted countries" in text
    assert "filler" not in text                                         # no rule words: dropped
    assert text.count("Users must complete identity verification") == 1  # de-duplicated


def test_trim_hard_cap_on_huge_rule_text():
    big = {"title": "T", "text_chunks": ["\n".join(f"Reward rule {i}: deposit {i} USDT" for i in range(2000))]}
    text = V.trim_announcement(big, cap=2000)
    assert 0 < len(text) <= 2000


def test_lite_message_is_short_and_carries_excerpt(monkeypatch):
    monkeypatch.delenv("SCOUT_COUNTRY", raising=False)
    excerpt = V.trim_announcement(DETAIL)
    msg = V.build_lite_message(camp(), excerpt, NOW)
    assert msg.startswith(f"VERIFY CAMPAIGN {CODE}")
    assert excerpt in msg
    assert '"final_verdict":"DO_IT|MAYBE|SKIP"' in msg and "fetch_campaign_details" not in msg
    assert len(msg) < len(excerpt) + 1400
    assert "global" in msg
    monkeypatch.setenv("SCOUT_COUNTRY", "Nigeria")
    msg = V.build_lite_message(camp(), excerpt, NOW)
    assert "open to Nigeria" in msg and "Nigeria excluded" in msg
    assert len(V.LITE_INSTRUCTIONS) < 400


# ---------------------------------------------------------------- verify_report(mode="lite"), fake children

class FakeChild:
    def __init__(self, out, calls, kwargs):
        self.out, self.calls, self.kwargs = out, calls, kwargs

    def run(self, message, session_id=None, timeout_seconds=None):
        self.calls.append({"message": message, "session_id": session_id, **self.kwargs})
        return type("R", (), {"output": self.out})()


def maker(out, calls):
    return lambda parent, **kw: FakeChild(out, calls, kw)


def test_lite_report_prefetches_and_passes_no_tools():
    calls, fetched = [], []
    out = Verification(code=CODE, action="downgrade", final_verdict="SKIP", reason="needs a deposit")
    recs = V.verify_report(object(), ScoutReport(summary="", campaigns=[camp()]), session_prefix="t",
                           now=NOW, make_child=maker(out, calls), mode="lite",
                           fetch=lambda code: fetched.append(code) or DETAIL)
    assert fetched == [CODE]
    (c,) = calls
    assert c["tools"] == [] and c["output_type"] is Verification
    assert c["instructions"] == V.LITE_INSTRUCTIONS
    assert "1,000 USDC" in c["message"] and len(c["message"]) < 4000
    (r,) = recs
    assert (r.final_verdict, r.status, r.mode) == ("SKIP", "downgraded", "lite")
    assert r.seconds >= 0


def test_lite_upgrade_still_ignored():
    calls = []
    out = Verification(code=CODE, action="confirm", final_verdict="DO_IT", reason="looks great")
    (r,) = V.verify_report(object(), ScoutReport(summary="", campaigns=[camp("MAYBE")]), session_prefix="t",
                           now=NOW, make_child=maker(out, calls), mode="lite", fetch=lambda code: DETAIL)
    assert (r.final_verdict, r.status) == ("MAYBE", "confirmed")
    assert any("upgrade" in n for n in r.notes)


def test_lite_fetch_error_skips_model():
    calls = []
    (r,) = V.verify_report(object(), ScoutReport(summary="", campaigns=[camp("DO_IT")]), session_prefix="t",
                           now=NOW, make_child=maker(None, calls), mode="lite",
                           fetch=lambda code: {"error": "binance fetch failed: 503"})
    assert calls == []
    assert (r.status, r.final_verdict, r.mode) == ("unverified", "DO_IT", "lite")
    assert "announcement fetch failed" in r.error


def test_full_mode_unchanged():
    calls = []
    out = Verification(code=CODE, action="confirm", final_verdict="MAYBE", reason="ok")
    (r,) = V.verify_report(object(), ScoutReport(summary="", campaigns=[camp()]), session_prefix="t",
                           now=NOW, make_child=maker(out, calls))
    assert len(calls[0]["tools"]) == 1                           # fetch_campaign_details
    assert "fetch_campaign_details" in calls[0]["message"] and r.mode == "full"


# ---------------------------------------------------------------- integration: real openminion, mock servers

@pytest.fixture
def lite_env(tmp_path, monkeypatch, offline_tools):
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy") + ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("SCOUT_COUNTRY", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("OPENMINION_HOME", str(tmp_path))
    monkeypatch.setenv("OPENMINION_DATA_ROOT", str(tmp_path / ".openminion"))
    # These integration tests exercise the OpenMinion (sdk) lite path; the default transport is
    # direct, which test_lite_direct_transport_against_mock covers by unsetting this.
    monkeypatch.setenv("SCOUT_LITE_TRANSPORT", "sdk")

    def first_is_maybe(msgs):
        out = tam.honest_final(msgs)
        if out["campaigns"]:
            out["campaigns"][0].update(verdict="MAYBE", deadline_utc="")
        return out

    servers = []

    def make(verify_mode="confirm"):
        llm = ScriptedLLM(first_is_maybe, mode="script", verify_mode=verify_mode)
        srv, url = serve(llm)
        servers.append(srv)
        return llm, url

    monkeypatch.setenv("SCOUT_FALLBACK", "0")
    yield make, monkeypatch
    for s in servers:
        s.shutdown()


def _verify_requests(llm):
    return [q for q in llm.requests if "VERIFY CAMPAIGN" in json.dumps(q.get("messages"))
            and (q.get("tool_choice") or {}) == {}]


@pytest.mark.integration
@pytest.mark.parametrize("verify_mode,final,status", [("confirm", "MAYBE", "confirmed"),
                                                      ("downgrade", "SKIP", "downgraded")])
def test_lite_verifier_on_portal_mock(lite_env, tmp_path, verify_mode, final, status):
    make, mp = lite_env
    scout, u1 = make()
    portal, u2 = make(verify_mode)
    mp.setenv("SCOUT_PROVIDER", "near-ai")
    mp.setenv("NEAR_AI_API_KEY", "mock-near")
    mp.setenv("NEAR_AI_BASE_URL", u1)
    mp.setenv("NEAR_AI_MODEL", "mock-near-model")
    mp.setenv("SCOUT_VERIFIER_PROVIDER", "cortensor-portal")
    mp.setenv("SCOUT_VERIFIER_MODEL", "oss-20b")
    mp.setenv("CORTENSOR_API_KEY", "mock-portal")
    mp.setenv("CORTENSOR_BASE_URL", u2)
    from airdrop_scout.agent import run_scout
    choice = choose_provider()
    res = run_scout(choice, config_dir=tmp_path / ".openminion", days=2, timeout_seconds=60,
                    session_id="lite", verify_timeout_seconds=60, max_verify=1,
                    verifier=verifier_choice(choice), log=lambda m: None)
    assert res.ok, res.error
    r = res.verifications[0]
    assert (r.final_verdict, r.status, r.mode, r.provider) == (final, status, "lite", "cortensor-portal:oss-20b"), r
    assert portal.lite_calls and not portal.verify_calls          # answered without a tool call
    vreqs = _verify_requests(portal)
    assert vreqs, "no verifier request reached the Portal mock"
    for q in vreqs:
        assert not q.get("tools")                                  # no tools advertised at all
        assert q.get("max_tokens") == 3000 and q.get("model") == "oss-20b"
        user = [m["content"] for m in q["messages"] if m.get("role") == "user" and "VERIFY" in str(m.get("content"))]
        assert user and "Announcement excerpt" in user[-1] and len(user[-1]) < 4000
    cfg = json.loads((tmp_path / ".openminion" / "agents-verifier-cortensor-portal-lite.json").read_text())
    assert cfg["providers"]["openai"]["timeout_seconds"] == 118
    assert "mock-portal" not in json.dumps(cfg)


@pytest.mark.integration
def test_scout_on_portal_gets_lite_verifier_on_its_own_runtime(lite_env, tmp_path):
    make, mp = lite_env
    portal, url = make()
    mp.setenv("SCOUT_PROVIDER", "cortensor-portal")
    mp.setenv("CORTENSOR_API_KEY", "mock-portal")
    mp.setenv("CORTENSOR_BASE_URL", url)
    from airdrop_scout.agent import run_scout
    res = run_scout(choose_provider(), config_dir=tmp_path / ".openminion", days=2, timeout_seconds=60,
                    session_id="lite2", verify_timeout_seconds=60, max_verify=1, log=lambda m: None)
    assert res.ok, res.error
    r = res.verifications[0]
    assert (r.status, r.mode, r.provider) == ("confirmed", "lite", "cortensor-portal:oss-20b"), r
    assert portal.lite_calls and not portal.verify_calls
    assert (tmp_path / ".openminion" / "agents-verifier-cortensor-portal-lite.json").exists()
    scout_cfg = json.loads((tmp_path / ".openminion" / "agents.json").read_text())
    assert "max_tokens" not in scout_cfg["providers"]["openai"]   # the scout keeps its long timeout
    assert scout_cfg["providers"]["openai"]["timeout_seconds"] == 480


# ---------------------------------------------------------------- lite-direct fallback transport

def test_parse_json_reply_handles_fences_and_prose():
    assert V.parse_json_reply('```json\n{"a": 1}\n```') == {"a": 1}
    assert V.parse_json_reply('Sure. {"a": {"b": 2}} done') == {"a": {"b": 2}}
    with pytest.raises(ValueError):
        V.parse_json_reply("no json here")


def test_lite_transport_setting():
    from airdrop_scout.config import lite_transport
    assert lite_transport({}) == "direct"
    assert lite_transport({"SCOUT_LITE_TRANSPORT": "Direct"}) == "direct"
    with pytest.raises(ValueError):
        lite_transport({"SCOUT_LITE_TRANSPORT": "grpc"})


def test_direct_child_maps_http_504_to_provider_timeout():
    import io
    import urllib.error

    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 504, "Gateway Timeout", {}, io.BytesIO(b"upstream timeout"))

    make = V.direct_child_factory(base_url="http://x/v1", api_key="k", model="oss-20b", timeout=110,
                                  max_tokens=1500, opener=opener)
    (r,) = V.verify_report(None, ScoutReport(summary="", campaigns=[camp()]), session_prefix="t", now=NOW,
                           make_child=make, mode="lite", fetch=lambda code: DETAIL)
    assert r.status == "unverified" and r.error.startswith("ProviderError TIMEOUT") and "504" in r.error


def test_direct_child_bad_reply_is_validation_error():
    class Resp:
        def read(self):
            return json.dumps({"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}).encode()

    make = V.direct_child_factory(base_url="http://x/v1", api_key="k", model="gemma4", timeout=110,
                                  max_tokens=1500, opener=lambda req, timeout: Resp())
    (r,) = V.verify_report(None, ScoutReport(summary="", campaigns=[camp()]), session_prefix="t", now=NOW,
                           make_child=make, mode="lite", fetch=lambda code: DETAIL)
    assert r.status == "unverified" and "did not validate" in r.error
    assert "finish_reason=length" in r.error and "content_chars=0" in r.error   # why it was empty


@pytest.mark.integration
def test_lite_direct_transport_against_mock(lite_env, tmp_path):
    make, mp = lite_env
    portal, url = make("downgrade")
    mp.setenv("CORTENSOR_API_KEY", "mock-portal")
    mp.setenv("CORTENSOR_BASE_URL", url)
    mp.delenv("SCOUT_LITE_TRANSPORT", raising=False)   # direct is the default transport now
    from airdrop_scout.agent import _verify_on
    from airdrop_scout.config import _preset_choice
    import os
    v = _preset_choice("cortensor-portal", dict(os.environ), model_override="oss-20b")
    report = ScoutReport(summary="", campaigns=[camp("MAYBE")])
    mp.setattr(V, "_default_fetch", lambda code: DETAIL)
    recs = _verify_on(v, report, config_dir=tmp_path, session_id="d", max_verify=1, verify_timeout_seconds=60)
    (r,) = recs
    assert (r.final_verdict, r.status, r.mode, r.provider) == ("SKIP", "downgraded", "lite", "cortensor-portal:oss-20b")
    assert any("not through OpenMinion" in n for n in r.notes)
    (q,) = portal.requests                       # exactly one request, no OpenMinion side calls
    assert not q.get("tools") and q["max_tokens"] == 3000 and q["model"] == "oss-20b"
    assert [m["role"] for m in q["messages"]] == ["system", "user"]


def test_excerpt_cap_setting(monkeypatch):
    from airdrop_scout.config import lite_excerpt_chars
    assert lite_excerpt_chars({}) == 600
    assert lite_excerpt_chars({"SCOUT_LITE_EXCERPT_CHARS": "900"}) == 900
    monkeypatch.setenv("SCOUT_LITE_EXCERPT_CHARS", "300")
    calls = []
    out = Verification(code=CODE, action="confirm", final_verdict="MAYBE", reason="ok")
    V.verify_report(object(), ScoutReport(summary="", campaigns=[camp()]), session_prefix="t", now=NOW,
                    make_child=maker(out, calls), mode="lite", fetch=lambda code: DETAIL)
    excerpt = calls[0]["message"].split("<<<\n", 1)[1].split("\n>>>", 1)[0]
    assert 0 < len(excerpt) <= 300


def test_check_aspect_copied_from_prompt_placeholder_is_tolerated():
    # Portal oss-20b (2026-12-01) put the prompt's "cost|trading_volume|..." into aspect.
    from airdrop_scout.models import Verification
    v = Verification.model_validate({
        "code": "x" * 32, "action": "downgrade", "final_verdict": "SKIP", "reason": "needs trading",
        "checks": [{"aspect": "cost|trading_volume|kyc|region|deadline", "ok": False, "note": "deposit"},
                   {"aspect": "Trading_Volume", "ok": False},
                   {"aspect": "something else", "ok": True}]})
    assert [c.aspect for c in v.checks] == ["cost", "trading_volume", "other"]
    assert v.final_verdict == "SKIP"


def test_lite_prompt_shows_one_aspect_per_check(monkeypatch):
    monkeypatch.delenv("SCOUT_COUNTRY", raising=False)
    msg = V.build_lite_message(camp(), V.trim_announcement(DETAIL), NOW)
    assert '"aspect":"cost|' not in msg and '{"aspect":"cost","ok"' in msg


def test_direct_lite_sends_low_reasoning_by_default(monkeypatch):
    """Portal's oss-20b timed out at 118 s with default reasoning; low effort answered in 46-65 s (2026-12-06)."""
    import json as _json
    from airdrop_scout.verifier import DirectLiteChild
    sent = {}

    class _Resp:
        def read(self):
            return _json.dumps({"choices": [{"message": {"content": "not json"}, "finish_reason": "stop"}]}).encode()

    def opener(req, timeout):
        sent.update(_json.loads(req.data))
        return _Resp()

    for env, want in ((None, "low"), ("high", "high"), ("off", None)):
        if env is None:
            monkeypatch.delenv("SCOUT_LITE_REASONING", raising=False)
        else:
            monkeypatch.setenv("SCOUT_LITE_REASONING", env)
        sent.clear()
        child = DirectLiteChild(base_url="http://x", api_key="k", model="oss-20b", timeout=5, max_tokens=10, opener=opener)
        try:
            child.run("hi")
        except Exception:
            pass
        assert sent.get("reasoning_effort") == want
        assert sent["messages"][0]["content"].startswith("Reasoning: ") == (want is not None)


def test_direct_transport_bad_url_and_garbage_reply_are_provider_errors():
    # With direct as the default transport, a malformed CORTENSOR_BASE_URL must end as an
    # "unverified" record (ProviderError), never an uncaught ValueError that kills the run.
    from openminion import ProviderError
    child = V.DirectLiteChild(base_url="not a url", api_key="k", model="oss-20b", timeout=5, max_tokens=10)
    with pytest.raises(ProviderError, match="bad base URL"):
        child.run("hi")

    class Resp:
        def read(self):
            return b"<html>502 Bad Gateway</html>"
    child = V.DirectLiteChild(base_url="http://x/v1", api_key="k", model="oss-20b", timeout=5, max_tokens=10,
                              opener=lambda req, timeout: Resp())
    with pytest.raises(ProviderError, match="non-JSON response"):
        child.run("hi")
    child = V.DirectLiteChild(base_url="http://x/v1", api_key="k", model="oss-20b", timeout=5, max_tokens=10,
                              opener=lambda req, timeout: (_ for _ in ()).throw(ConnectionResetError("reset")))
    with pytest.raises(ProviderError, match="ConnectionResetError"):
        child.run("hi")


def test_verify_report_bad_portal_url_marks_unverified(monkeypatch):
    report = ScoutReport(summary="", campaigns=[camp("MAYBE", deadline="")])   # no deadline: no auto-downgrade
    monkeypatch.setattr(V, "_default_fetch", lambda code: DETAIL)
    make = V.direct_child_factory(base_url="not a url", api_key="k", model="oss-20b", timeout=5, max_tokens=10)
    (r,) = V.verify_report(None, report, session_prefix="t", timeout_seconds=5, max_verify=1, mode="lite",
                           make_child=make)
    assert r.status == "unverified" and "bad base URL" in r.error
