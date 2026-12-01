"""Provider fallback: OpenRouter primary -> NEAR AI Cloud (OpenAI-compatible) once.

Two scripted local OpenAI-compatible servers stand in for OpenRouter and NEAR AI
Cloud; a real openminion Agent / subagent talks to both. No key, no network."""
import json

import pytest

from airdrop_scout.config import build_config, choose_provider, fallback_choice
from mock_openai import ScriptedLLM, serve
import test_agent_mock as tam

ENV_KEYS = ("SCOUT_PROVIDER", "SCOUT_MODEL", "SCOUT_BASE_URL", "OPENROUTER_API_KEY", "OPENAI_API_KEY",
            "CORTENSOR_API_KEY", "NEAR_AI_API_KEY", "NEAR_AI_BASE_URL", "NEAR_AI_MODEL", "SCOUT_FALLBACK")


# --- config -----------------------------------------------------------------

def test_fallback_choice_needs_near_key():
    primary = choose_provider({"SCOUT_PROVIDER": "openrouter"})
    assert fallback_choice(primary, {}) is None
    fb = fallback_choice(primary, {"NEAR_AI_API_KEY": "k", "SCOUT_MODEL": "google/gemma-4-31b-it:free"})
    assert (fb.preset, fb.provider, fb.key_env) == ("near-ai", "openai", "NEAR_AI_API_KEY")
    assert fb.model == "openai/gpt-4.1-mini"          # SCOUT_MODEL is the primary's, not NEAR's
    assert fallback_choice(primary, {"NEAR_AI_API_KEY": "k", "NEAR_AI_MODEL": "Qwen/x"}).model == "Qwen/x"
    assert fallback_choice(primary, {"NEAR_AI_API_KEY": "k", "SCOUT_FALLBACK": "0"}) is None
    near = choose_provider({"SCOUT_PROVIDER": "near"})
    assert near.preset == "near-ai" and fallback_choice(near, {"NEAR_AI_API_KEY": "k"}) is None


def test_near_config_is_openai_compatible_block_without_secret():
    env = {"NEAR_AI_API_KEY": "secret-value", "SCOUT_BASE_URL": "http://ignored/v1"}
    cfg = build_config(fallback_choice(choose_provider({"SCOUT_PROVIDER": "openrouter"}), env), env=env)
    block = cfg["providers"]["openai"]
    assert block["base_url"] == "https://cloud-api.near.ai/v1"   # SCOUT_BASE_URL is the primary's
    assert block["api_key_env"] == "NEAR_AI_API_KEY" and block["model"] == "openai/gpt-4.1-mini"
    assert "secret-value" not in json.dumps(cfg)
    env["NEAR_AI_BASE_URL"] = "http://127.0.0.1:9/v1/"
    assert build_config(fallback_choice(choose_provider({"SCOUT_PROVIDER": "openrouter"}), env),
                        env=env)["providers"]["openai"]["base_url"] == "http://127.0.0.1:9/v1"


# --- integration ------------------------------------------------------------

@pytest.fixture
def two_providers(tmp_path, monkeypatch, offline_tools):
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy") + ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("OPENMINION_HOME", str(tmp_path))
    monkeypatch.setenv("OPENMINION_DATA_ROOT", str(tmp_path / ".openminion"))
    servers = []

    def start(primary_mode, near=True, near_mode="script"):
        def first_is_maybe(msgs):  # give the verifier something to check
            out = tam.honest_final(msgs)
            if out["campaigns"]:
                out["campaigns"][0].update(verdict="MAYBE", deadline_utc="")
            return out
        prim = ScriptedLLM(first_is_maybe, mode=primary_mode)
        srv, url = serve(prim)
        servers.append(srv)
        monkeypatch.setenv("SCOUT_PROVIDER", "openrouter")
        monkeypatch.setenv("OPENROUTER_API_KEY", "mock-openrouter")
        monkeypatch.setenv("SCOUT_BASE_URL", url)
        nearllm = None
        if near:
            nearllm = ScriptedLLM(first_is_maybe, mode=near_mode)
            nsrv, nurl = serve(nearllm)
            servers.append(nsrv)
            monkeypatch.setenv("NEAR_AI_API_KEY", "mock-near")
            monkeypatch.setenv("NEAR_AI_BASE_URL", nurl)
            monkeypatch.setenv("NEAR_AI_MODEL", "mock-near-model")
        primary = choose_provider()
        return prim, nearllm, primary, fallback_choice(primary)

    yield start
    for s in servers:
        s.shutdown()


def _run(choice, fb, tmp_path, logs):
    from airdrop_scout.agent import run_scout
    return run_scout(choice, config_dir=tmp_path / ".openminion", days=2, timeout_seconds=60,
                     session_id="fb", verify_timeout_seconds=60, max_verify=1, fallback=fb,
                     log=logs.append)


@pytest.mark.integration
@pytest.mark.parametrize("mode,status", [("http_402", 402), ("http_429", 429)])
def test_primary_402_or_429_falls_back_to_near(two_providers, tmp_path, mode, status):
    prim, near, choice, fb = two_providers(mode)
    logs = []
    res = _run(choice, fb, tmp_path, logs)
    assert res.ok, res.error
    assert res.provider == "near-ai:mock-near-model"
    assert [a["provider"] for a in res.attempts] == [f"openrouter:{choice.model}", "near-ai:mock-near-model"]
    assert res.attempts[0]["status_code"] == status and res.attempts[1]["ok"]
    assert prim.requests and near.requests                     # primary tried, NEAR answered
    assert near.verify_calls                                   # verifier ran on NEAR too
    assert res.verifications and all(r.provider == "near-ai:mock-near-model" for r in res.verifications)
    assert res.verifications[0].status == "confirmed"
    assert any("retrying scout + verifier once on near-ai:mock-near-model" in l for l in logs)
    assert any(l.startswith("[provider] answered by near-ai:mock-near-model") for l in logs)
    assert not (tmp_path / ".openminion" / "agents-near-ai.json").read_text().count("mock-near\"")


@pytest.mark.integration
def test_verifier_only_402_reverifies_on_near(two_providers, tmp_path):
    prim, near, choice, fb = two_providers("verify_402")
    logs = []
    res = _run(choice, fb, tmp_path, logs)
    assert res.ok and res.provider == f"openrouter:{choice.model}"   # scout stayed on OpenRouter
    assert [a["stage"] for a in res.attempts] == ["scout", "verifier"]
    r = res.verifications[0]
    assert (r.status, r.provider) == ("confirmed", "near-ai:mock-near-model"), r
    assert near.verify_calls == [r.code]
    vreqs = [q for q in near.requests if "VERIFY CAMPAIGN" in json.dumps(q.get("messages"))]
    names = {t["function"]["name"] for q in vreqs for t in (q.get("tools") or [])} - {"submit_output"}
    assert vreqs and names == {"fetch_campaign_details"}     # NEAR child got only the fetch tool


@pytest.mark.integration
def test_near_also_failing_reports_both(two_providers, tmp_path):
    _, near, choice, fb = two_providers("http_402", near_mode="http_429")
    logs = []
    res = _run(choice, fb, tmp_path, logs)
    assert not res.ok and res.error_kind == "provider" and res.provider.startswith("near-ai")
    assert [a["status_code"] for a in res.attempts] == [402, 429]
    assert "after primary openrouter" in res.error


@pytest.mark.integration
def test_no_near_key_keeps_tools_only_path(two_providers, tmp_path, capsys):
    prim, near, choice, fb = two_providers("http_402", near=False)
    assert fb is None and near is None
    logs = []
    res = _run(choice, fb, tmp_path, logs)
    assert not res.ok and res.error_kind == "provider" and len(res.attempts) == 1
    assert any("no fallback provider configured" in l for l in logs)
    # The CLI exits 2 (provider error), which daily_run.sh turns into the tools-only brief.
    from airdrop_scout.__main__ import main
    assert main(["--env-file", str(tmp_path / "none"), "--out", str(tmp_path / "b"), "--days", "2",
                 "--timeout", "60", "--max-verify", "1", "--no-mark-seen"]) == 2


@pytest.mark.integration
def test_cli_records_provider_in_report_json(two_providers, tmp_path):
    two_providers("http_429")
    from airdrop_scout.__main__ import main
    out = tmp_path / "b"
    assert main(["--env-file", str(tmp_path / "none"), "--out", str(out), "--days", "2",
                 "--timeout", "60", "--max-verify", "1", "--no-mark-seen"]) == 0
    js = next(p for p in out.glob("*.json") if not p.name.endswith("-verify.json"))
    data = json.loads(js.read_text())
    assert data["provider"] == "near-ai:mock-near-model"
    assert data["provider_attempts"][0]["status_code"] == 429
    ver = json.loads(next(out.glob("*-verify.json")).read_text())
    assert ver and ver[0]["provider"] == "near-ai:mock-near-model"
    md = (out / "LATEST.md").read_text()
    assert "model: near-ai:mock-near-model" in md and "Provider fallback used" in md
