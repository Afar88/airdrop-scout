"""Verifier on another provider (SCOUT_VERIFIER_PROVIDER, e.g. Cortensor Portal).

Config checks plus one integration test: the scout runs on one scripted local
OpenAI-compatible server (standing in for NEAR AI) and the verifier subagent on
another (standing in for Cortensor Portal). Real openminion Agent / subagent,
no key, no network."""
import json

import pytest

from airdrop_scout.config import build_config, choose_provider, verifier_choice
from mock_openai import ScriptedLLM, serve
import test_agent_mock as tam

ENV_KEYS = ("SCOUT_PROVIDER", "SCOUT_MODEL", "SCOUT_BASE_URL", "OPENROUTER_API_KEY", "OPENAI_API_KEY",
            "CORTENSOR_API_KEY", "CORTENSOR_BASE_URL", "NEAR_AI_API_KEY", "NEAR_AI_BASE_URL",
            "NEAR_AI_MODEL", "SCOUT_FALLBACK", "SCOUT_VERIFIER_PROVIDER", "SCOUT_VERIFIER_MODEL",
            "SCOUT_VERIFIER_MODE", "SCOUT_LITE_TIMEOUT", "SCOUT_LITE_MAX_TOKENS", "SCOUT_LITE_TRANSPORT",
            "SCOUT_LITE_EXCERPT_CHARS")


def test_verifier_choice_rules():
    near = choose_provider({"SCOUT_PROVIDER": "near-ai"})
    assert verifier_choice(near, {}) is None                                  # default: same runtime
    v = verifier_choice(near, {"SCOUT_VERIFIER_PROVIDER": "portal", "CORTENSOR_API_KEY": "k"})
    assert (v.preset, v.model, v.key_env) == ("cortensor-portal", "oss-20b", "CORTENSOR_API_KEY")
    assert verifier_choice(near, {"SCOUT_VERIFIER_PROVIDER": "cortensor-portal", "CORTENSOR_API_KEY": "k",
                                  "SCOUT_VERIFIER_MODEL": "gemma4"}).model == "gemma4"   # override
    # secret not set (e.g. the CORTENSOR_API_KEY repo secret is missing): quietly same runtime
    assert verifier_choice(near, {"SCOUT_VERIFIER_PROVIDER": "cortensor-portal"}) is None
    same = choose_provider({"SCOUT_PROVIDER": "cortensor-portal"})
    assert verifier_choice(same, {"SCOUT_VERIFIER_PROVIDER": "cortensor-portal", "CORTENSOR_API_KEY": "k",
                                  "SCOUT_VERIFIER_MODEL": "oss-20b"}) is None   # identical to the scout
    with pytest.raises(ValueError):
        verifier_choice(near, {"SCOUT_VERIFIER_PROVIDER": "bybit"})


def test_portal_verifier_config_has_no_secret():
    env = {"CORTENSOR_API_KEY": "secret-value", "SCOUT_VERIFIER_PROVIDER": "cortensor-portal"}
    v = verifier_choice(choose_provider({"SCOUT_PROVIDER": "near-ai"}), env)
    block = build_config(v, env=env)["providers"]["openai"]
    assert block["base_url"] == "https://api.cortensor.app/v1" and block["model"] == "oss-20b"
    assert block["api_key_env"] == "CORTENSOR_API_KEY"
    assert "secret-value" not in json.dumps(build_config(v, env=env))


@pytest.fixture
def scout_and_portal(tmp_path, monkeypatch, offline_tools):
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy") + ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("OPENMINION_HOME", str(tmp_path))
    monkeypatch.setenv("OPENMINION_DATA_ROOT", str(tmp_path / ".openminion"))

    def first_is_maybe(msgs):
        out = tam.honest_final(msgs)
        if out["campaigns"]:
            out["campaigns"][0].update(verdict="MAYBE", deadline_utc="")
        return out

    scout = ScriptedLLM(first_is_maybe, mode="script")
    portal = ScriptedLLM(first_is_maybe, mode="script")
    s1, u1 = serve(scout)
    s2, u2 = serve(portal)
    monkeypatch.setenv("SCOUT_PROVIDER", "near-ai")
    monkeypatch.setenv("NEAR_AI_API_KEY", "mock-near")
    monkeypatch.setenv("NEAR_AI_BASE_URL", u1)
    monkeypatch.setenv("NEAR_AI_MODEL", "mock-near-model")
    monkeypatch.setenv("SCOUT_FALLBACK", "0")
    monkeypatch.setenv("SCOUT_VERIFIER_PROVIDER", "cortensor-portal")
    monkeypatch.setenv("CORTENSOR_API_KEY", "mock-portal")
    monkeypatch.setenv("CORTENSOR_BASE_URL", u2)
    yield scout, portal
    s1.shutdown()
    s2.shutdown()


@pytest.mark.integration
def test_verifier_runs_on_portal_while_scout_stays_on_near(scout_and_portal, tmp_path, monkeypatch):
    scout, portal = scout_and_portal
    monkeypatch.setenv("SCOUT_VERIFIER_MODE", "full")      # the tool-using verifier; lite is tested below
    from airdrop_scout.agent import run_scout
    choice = choose_provider()
    v = verifier_choice(choice)
    logs = []
    res = run_scout(choice, config_dir=tmp_path / ".openminion", days=2, timeout_seconds=60,
                    session_id="vp", verify_timeout_seconds=60, max_verify=1, verifier=v,
                    log=logs.append)
    assert res.ok, res.error
    assert res.provider == "near-ai:mock-near-model"
    assert scout.requests and not scout.verify_calls            # scout server never verified
    assert portal.verify_calls                                   # the verifier ran on "Portal"
    r = res.verifications[0]
    assert (r.status, r.provider) == ("confirmed", "cortensor-portal:oss-20b"), r
    vreqs = [q for q in portal.requests if "VERIFY CAMPAIGN" in json.dumps(q.get("messages"))]
    assert vreqs and all(q.get("model") == "oss-20b" for q in vreqs)
    names = {t["function"]["name"] for q in vreqs for t in (q.get("tools") or [])} - {"submit_output"}
    assert names == {"fetch_campaign_details"}
    assert any("(verifier: cortensor-portal:oss-20b)" in l for l in logs)
    cfg = (tmp_path / ".openminion" / "agents-verifier-cortensor-portal.json").read_text()
    assert "mock-portal" not in cfg
