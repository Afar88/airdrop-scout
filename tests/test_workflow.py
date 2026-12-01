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
    assert on["schedule"] == [{"cron": "30 10 * * *"}]   # 10:30 UTC = 11:30 WAT
    assert "workflow_dispatch" in on
    assert wf["permissions"]["contents"] == "write"
    run = next(s for s in wf["jobs"]["scout"]["steps"] if s.get("id") == "scout")
    assert run["env"]["OPENROUTER_API_KEY"] == "${{ secrets.OPENROUTER_API_KEY }}"
    assert "scripts/daily_run.sh" in run["run"]
    commit = wf["jobs"]["scout"]["steps"][-1]["run"]
    assert "git add briefs/" in commit and "git add -f seen.json" in commit


def test_daily_script_syntax_and_modes():
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)
    text = SCRIPT.read_text()
    assert '--dry-run' in text and 'OPENROUTER_API_KEY' in text and 'SCOUT_PROVIDER=openrouter' in text
    assert 'no-key tools-only mode' in text
