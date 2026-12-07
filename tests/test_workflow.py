"""Static checks for the daily GitHub Actions job (no network)."""
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows" / "daily-scout.yml"
SCRIPT = ROOT / "scripts" / "daily_run.sh"


def test_workflow_schedule_dispatch_and_secret():
    wf = yaml.safe_load(WF.read_text())
    on = wf.get("on", wf.get(True))            # PyYAML reads the bare key `on` as True
    # three off-peak tries a day (11:17, 13:47, 16:23 WAT); a check job skips once one succeeded
    assert on["schedule"] == [{"cron": "17 10 * * *"}, {"cron": "47 12 * * *"}, {"cron": "23 15 * * *"}]
    assert "workflow_dispatch" in on
    assert wf["permissions"]["contents"] == "write"
    run = next(s for s in wf["jobs"]["scout"]["steps"] if s.get("id") == "scout")
    assert run["env"]["OPENROUTER_API_KEY"] == "${{ secrets.OPENROUTER_API_KEY }}"
    # optional NEAR AI Cloud fallback key: passed through, never required
    assert run["env"]["NEAR_AI_API_KEY"] == "${{ secrets.NEAR_AI_API_KEY }}"
    # optional Cortensor Portal key for the verifier, opt-in by repo variable
    assert run["env"]["CORTENSOR_API_KEY"] == "${{ secrets.CORTENSOR_API_KEY }}"
    assert run["env"]["SCOUT_VERIFIER_PROVIDER"] == "${{ vars.SCOUT_VERIFIER_PROVIDER || '' }}"
    assert run["env"]["SCOUT_COUNTRY"] == "${{ vars.SCOUT_COUNTRY || '' }}"
    assert "scripts/daily_run.sh" in run["run"]
    steps = wf["jobs"]["scout"]["steps"]
    names = [st.get("name") for st in steps]
    commit = next(st for st in steps if st.get("name") == "Commit brief and seen.json")["run"]
    tg = steps[-1]
    assert names.index("Send brief to Telegram") > names.index("Commit brief and seen.json")
    assert tg["env"]["TELEGRAM_BOT_TOKEN"] == "${{ secrets.TELEGRAM_BOT_TOKEN }}"
    assert tg["env"]["TELEGRAM_CHAT_ID"] == "${{ secrets.TELEGRAM_CHAT_ID }}"
    assert tg["continue-on-error"] is True and "send_telegram.py" in tg["run"]
    assert "git add briefs/" in commit and "git add -f seen.json" in commit


def test_daily_script_syntax_and_modes():
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)
    text = SCRIPT.read_text()
    assert '--dry-run' in text and 'OPENROUTER_API_KEY' in text and 'SCOUT_PROVIDER=openrouter' in text
    assert 'no-key tools-only mode' in text
    assert 'NEAR_AI_API_KEY' in text and 'SCOUT_PROVIDER=near-ai' in text


def test_daily_script_no_keys_runs_tools_only(tmp_path):
    # With neither key the script must take the tools-only branch (fake python records the call).
    fake = tmp_path / "py"
    fake.write_text('#!/usr/bin/env bash\necho "ARGS:$*"\n')
    fake.chmod(0o755)
    import os
    env = {k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY", "NEAR_AI_API_KEY")}
    env.update(PYTHON=str(fake), GITHUB_OUTPUT=str(tmp_path / "out"))
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=True)
    assert "ARGS:-m airdrop_scout --dry-run" in r.stdout
    assert (tmp_path / "out").read_text().strip() == "mode=tools-only"


def test_daily_script_near_key_skips_shell_retry(tmp_path):
    # OpenRouter fails (exit 2) with a NEAR key set: Python already tried NEAR once, so no
    # second shell retry; the script goes straight to the tools-only fallback brief.
    fake = tmp_path / "py"
    fake.write_text('#!/usr/bin/env bash\necho "ARGS:$* PROVIDER:$SCOUT_PROVIDER"\n'
                    'case "$*" in *--dry-run*) exit 0;; *) exit 2;; esac\n')
    fake.chmod(0o755)
    import os
    env = dict(os.environ, PYTHON=str(fake), GITHUB_OUTPUT=str(tmp_path / "out"),
               OPENROUTER_API_KEY="x", NEAR_AI_API_KEY="y", SCOUT_RETRY_WAIT="0")
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=True)
    assert r.stdout.count("PROVIDER:openrouter") == 2          # one agent run + tools-only
    assert "retrying once" not in r.stdout and "fallback=near-ai:" in r.stdout
    assert "mode=tools-only-fallback" in (tmp_path / "out").read_text()


def test_daily_script_portal_verifier_caps_checks(tmp_path):
    fake = tmp_path / "py"
    fake.write_text('#!/usr/bin/env bash\necho "ARGS:$*"\n')
    fake.chmod(0o755)
    import os
    base = {k: v for k, v in os.environ.items() if k not in ("CORTENSOR_API_KEY", "NEAR_AI_API_KEY")}
    env = dict(base, PYTHON=str(fake), GITHUB_OUTPUT=str(tmp_path / "out"), OPENROUTER_API_KEY="x",
               SCOUT_VERIFIER_PROVIDER="cortensor-portal", CORTENSOR_API_KEY="c")
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=True)
    assert "--max-verify 2 --verify-timeout 300" in r.stdout and "Verifier on Cortensor Portal" in r.stdout
    env.pop("CORTENSOR_API_KEY")
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=True)
    assert "--max-verify" not in r.stdout and "CORTENSOR_API_KEY is not set" in r.stdout


def test_tests_workflow_is_offline_and_secret_free():
    tw = ROOT / ".github" / "workflows" / "tests.yml"
    text = tw.read_text()
    wf = yaml.safe_load(text)
    on = wf.get("on", wf.get(True))
    assert "push" in on and "pull_request" in on
    assert "secrets." not in text and wf["permissions"] == {"contents": "read"}
    steps = wf["jobs"]["pytest"]["steps"]
    assert any("python -m pytest" in (s.get("run") or "") for s in steps)
    assert not any("-m live" in (s.get("run") or "") for s in steps)


def _fake_py(tmp_path, body):
    fake = tmp_path / "py"
    fake.write_text('#!/usr/bin/env bash\necho "ARGS:$*"\n' + body)
    fake.chmod(0o755)
    return fake


def test_daily_script_fallback_updates_latest_and_does_not_count_as_agent(tmp_path):
    import os
    fake = _fake_py(tmp_path, 'case "$*" in *--dry-run*) exit 0;; *) exit 3;; esac\n')
    env = {k: v for k, v in os.environ.items() if k != "NEAR_AI_API_KEY"}
    env.update(PYTHON=str(fake), GITHUB_OUTPUT=str(tmp_path / "out"), OPENROUTER_API_KEY="x")
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
    assert r.returncode == 0                                     # still committed
    assert "--dry-run --days 2 --no-mark-seen --write-latest" in r.stdout
    out = (tmp_path / "out").read_text()
    assert "mode=tools-only-fallback" in out and "FAILED=1" in out and "mode=agent" not in out
    assert "next scheduled try still runs" in r.stdout


def test_daily_script_feed_outage_is_its_own_mode(tmp_path):
    import os
    fake = _fake_py(tmp_path, 'case "$*" in *--dry-run*) exit 0;; *) exit 7;; esac\n')
    env = {k: v for k, v in os.environ.items() if k != "NEAR_AI_API_KEY"}
    env.update(PYTHON=str(fake), GITHUB_OUTPUT=str(tmp_path / "out"), OPENROUTER_API_KEY="x")
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "--dry-run" not in r.stdout     # the agent's outage brief is kept
    out = (tmp_path / "out").read_text()
    assert "mode=feeds-outage" in out and "FAILED=1" in out and "mode=agent" not in out


def test_daily_script_no_key_outage_still_commits(tmp_path):
    import os
    fake = _fake_py(tmp_path, "exit 7\n")
    env = {k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY", "NEAR_AI_API_KEY")}
    env.update(PYTHON=str(fake), GITHUB_OUTPUT=str(tmp_path / "out"))
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "Feed outage (exit 7)" in r.stdout


def test_guard_counts_only_agent_commits():
    import json
    import re
    import shutil
    wf = yaml.safe_load(WF.read_text())
    guard = wf["jobs"]["check"]["steps"][0]["run"]
    assert "gh run list" not in guard and "--status success" not in guard
    expr = re.search(r"--jq '([^']+)'", guard).group(1)
    assert "[agent]" in expr.replace("\\\\", "")
    if not shutil.which("jq"):
        return
    commits = [{"commit": {"message": m}} for m in (
        "chore(brief): daily scout 2026-12-07 [tools-only-fallback]",
        "chore(brief): daily scout 2026-12-07 [feeds-outage]",
        "fix something [agent] mention")]
    run = lambda data: subprocess.run(["jq", expr], input=json.dumps(data), capture_output=True,
                                      text=True, check=True).stdout.strip()
    assert run(commits) == "0"
    assert run(commits + [{"commit": {"message": "chore(brief): daily scout 2026-12-07 [agent]"}}]) == "1"
