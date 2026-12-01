"""Re-run only the verifier subagents on a saved brief, on one provider.

    python scripts/verify_saved.py briefs/2026-12-01.json --provider cortensor-portal --model gemma4
    python scripts/verify_saved.py runs/2026-12-01-portal-report.json --model oss-20b --mode lite

Useful to test a provider (for example Cortensor Portal) on the verifier step without paying
for a new scout turn. Reads the saved ScoutReport JSON, verifies its DO_IT / MAYBE picks with
the real openminion.subagent, and prints one line per campaign plus timing. The key comes from
the preset's env var (CORTENSOR_API_KEY, NEAR_AI_API_KEY, ...); it is never printed.
Writes nothing unless --out is given.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("report")
    p.add_argument("--provider", default="cortensor-portal")
    p.add_argument("--model", default=None)
    p.add_argument("--max-verify", type=int, default=1)
    p.add_argument("--timeout", type=float, default=None,
                   help="turn timeout per campaign (default 300 lite, 600 full)")
    p.add_argument("--mode", choices=["auto", "full", "lite"], default="auto",
                   help="verifier mode (auto = lite on cortensor-portal)")
    p.add_argument("--transport", choices=["sdk", "direct"], default=None,
                   help="lite transport: sdk (openminion.subagent, default) or direct (plain HTTP)")
    p.add_argument("--out", default=None, help="write the verification records JSON here")
    a = p.parse_args(argv)

    from airdrop_scout.config import (_preset_choice, PRESETS, VERIFIER_DEFAULT_MODEL, isolate_openminion_home,
                                      verifier_mode)
    import os
    data_root = isolate_openminion_home(ROOT)
    if a.provider not in PRESETS:
        print(f"unknown provider {a.provider}", file=sys.stderr)
        return 1
    choice = _preset_choice(a.provider, dict(os.environ),
                            model_override=a.model or VERIFIER_DEFAULT_MODEL.get(a.provider))
    if not choice.has_key:
        print(f"{choice.key_env} is not set", file=sys.stderr)
        return 1
    from airdrop_scout.agent import _verify_on, apply_turn_token_budget
    from airdrop_scout.models import ScoutReport
    from airdrop_scout.verifier import records_json
    data = json.loads(Path(a.report).read_text())
    report = ScoutReport.model_validate({"summary": data.get("summary", ""), "campaigns": data["campaigns"]})
    apply_turn_token_budget()
    mode = a.mode if a.mode != "auto" else verifier_mode(choice.preset)
    if a.transport:
        os.environ["SCOUT_LITE_TRANSPORT"] = a.transport
    timeout = a.timeout or (300 if mode == "lite" else 600)
    t = time.time()
    sid = f"verify-saved-{time.strftime('%Y%m%d-%H%M%S')}"
    print(f"[verify-saved] provider={choice.preset}:{choice.model} picks="
          f"{sum(c.verdict in ('DO_IT', 'MAYBE') for c in report.campaigns)} max_verify={a.max_verify} "
          f"mode={mode} transport={os.environ.get('SCOUT_LITE_TRANSPORT', 'sdk') if mode == 'lite' else '-'} "
          f"turn_timeout={timeout:.0f}s",
          file=sys.stderr)
    records = _verify_on(choice, report, config_dir=data_root, session_id=sid,
                         max_verify=a.max_verify, verify_timeout_seconds=timeout, mode=mode)
    for r in records:
        print(f"[verify] {r.code[:16]} {r.original_verdict} -> {r.final_verdict} ({r.status}, {r.mode}, "
              f"{r.seconds:.1f}s) {r.reason}"
              + (f" error={r.error}" if r.error and r.error != r.reason else ""), file=sys.stderr)
        for chk in r.checks:
            print(f"   check {chk['aspect']}: ok={chk['ok']} {chk['note'][:160]}", file=sys.stderr)
    print(f"[verify-saved] {time.time() - t:.0f}s", file=sys.stderr)
    if a.out:
        Path(a.out).write_text(records_json(records) + "\n")
    return 0 if records and all(r.status != "unverified" for r in records) else 2


if __name__ == "__main__":
    sys.exit(main())
