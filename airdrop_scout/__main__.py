"""CLI: python -m airdrop_scout [--dry-run] [--days N] [--timeout S]

Exit codes: 0 ok, 1 no key / bad setting, 2 provider error, 3 timeout, 4 bad JSON, 6 token budget,
7 feed outage (no exchange feed could be read; the brief is still written and says so)."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
EXIT_FEED_OUTAGE = 7


def load_dotenv(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE lines); never overrides real env vars."""
    import os
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip().removeprefix("export ").strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="airdrop_scout", description=__doc__)
    p.add_argument("--days", type=int, default=2)
    p.add_argument("--dry-run", action="store_true", help="run tools against live Binance, no model call")
    p.add_argument("--timeout", type=float, default=None, help="per-run turn deadline in seconds")
    p.add_argument("--max-details", type=int, default=8)
    p.add_argument("--session", default=None, help="explicit OpenMinion session id")
    p.add_argument("--no-force-list", action="store_true", help="let the model decide whether to call list_recent_campaigns")
    p.add_argument("--no-mark-seen", action="store_true", help="do not remember covered campaigns")
    p.add_argument("--no-verify", action="store_true", help="skip the verifier subagent pass")
    p.add_argument("--max-verify", type=int, default=5, help="max DO_IT/MAYBE campaigns the verifier re-reads")
    p.add_argument("--verify-timeout", type=float, default=None, help="per-campaign verifier deadline in seconds")
    p.add_argument("--country", default=None,
                   help="only skip campaigns that exclude this country (sets SCOUT_COUNTRY; "
                        "default: global, no country rule)")
    p.add_argument("--write-latest", action="store_true",
                   help="--dry-run only: also write the brief to LATEST.md (the daily job's fallback)")
    p.add_argument("--out", default=str(PROJECT / "briefs"))
    p.add_argument("--env-file", default=str(PROJECT / ".env"))
    a = p.parse_args(argv)
    load_dotenv(Path(a.env_file))
    import os
    from .region import ENV as COUNTRY_ENV, label as country_label
    try:
        if a.country is not None:
            country_label({COUNTRY_ENV: a.country})        # validate before touching the env
            os.environ[COUNTRY_ENV] = a.country
        print(f"[scout] country rule: {country_label()}", file=sys.stderr)
    except ValueError as e:
        print(f"{e}", file=sys.stderr)
        return 1

    from .config import choose_provider, fallback_choice, isolate_openminion_home, verifier_choice
    data_root = isolate_openminion_home(PROJECT)  # must run before openminion builds a runtime

    from . import tools
    from .brief import render
    from .timeutil import WAT

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(WAT).strftime("%Y-%m-%d")

    if a.dry_run:
        from .dryrun import dry_run
        report, errors, info = dry_run(a.days, max_details=min(a.max_details, 5))
        md = render(report, provider="none (dry-run)", errors=errors,
                    sources=info.get("feeds_checked", ()), failed_sources=info.get("feeds_failed", ()))
        path = out / f"dry-run-{stamp}.md"
        path.write_text(md)
        if a.write_latest:
            (out / "LATEST.md").write_text(md)
        payload = report.model_dump()
        payload["provider"] = "none (dry-run)"
        payload["per_exchange"] = info.get("per_exchange", {})
        payload.update({k: info[k] for k in ("feed_errors", "feeds_checked", "feeds_failed", "feed_outage")
                        if k in info})
        (out / f"dry-run-{stamp}.json").write_text(json.dumps(payload, indent=2) + "\n")
        print(md)
        print(f"[dry-run] listed={info['listed']} per_exchange={json.dumps(info.get('per_exchange', {}))} "
              f"fetched={info['fetched']} wrote {path}", file=sys.stderr)
        if info.get("feed_outage"):
            print(f"[scout] FEED OUTAGE: no exchange feed could be read ({len(errors)} error(s)); "
                  f"exit {EXIT_FEED_OUTAGE}", file=sys.stderr)
            return EXIT_FEED_OUTAGE
        return 0

    choice = choose_provider()
    if choice.preset == "echo":
        print("No provider key found. Set SCOUT_PROVIDER and its key (see .env.example) or use --dry-run.",
              file=sys.stderr)
        return 1
    if not choice.has_key:
        print(f"{choice.key_env} is not set for SCOUT_PROVIDER={choice.preset}.", file=sys.stderr)
        return 1
    timeout = a.timeout or (900 if choice.preset == "cortensor-portal" else 300)
    try:
        verifier = None if a.no_verify else verifier_choice(choice)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    on_portal = (verifier or choice).preset == "cortensor-portal"
    from .config import verifier_mode
    try:
        lite = verifier_mode((verifier or choice).preset) == "lite"
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1

    from .agent import run_scout
    fallback = fallback_choice(choice)
    print(f"[scout] provider={choice.preset} model={choice.model} timeout={timeout:g}s "
          f"fallback={'%s:%s' % (fallback.preset, fallback.model) if fallback else ('none (scout is already on NEAR AI)' if choice.preset == 'near-ai' else 'none (NEAR_AI_API_KEY unset)')}"
          + (f" verifier={verifier.preset}:{verifier.model}" if verifier else ""),
          file=sys.stderr)
    res = run_scout(choice, fallback=fallback, config_dir=data_root, days=a.days, timeout_seconds=timeout,
                    session_id=a.session, max_details=a.max_details,
                    force_list_tool=not a.no_force_list, verify=not a.no_verify,
                    max_verify=a.max_verify, verifier=verifier,
                    verify_timeout_seconds=a.verify_timeout or (300 if on_portal and lite else
                                                                 600 if on_portal else 120))
    if not res.ok:
        print(f"[scout] {res.error_kind} failure (session={res.session_id}): {res.error}", file=sys.stderr)
        if res.raw_text:
            raw = out / f"failed-{stamp}.txt"
            raw.write_text(res.raw_text)
            print(f"[scout] raw model reply saved to {raw}", file=sys.stderr)
        return {"provider": 2, "timeout": 3, "validation": 4, "budget": 6}.get(res.error_kind, 5)

    from .verifier import apply_verifications, records_json
    report = apply_verifications(res.report, res.verifications)
    md = render(report, provider=res.provider, verifications=res.verifications,
                verify_enabled=not a.no_verify, attempts=res.attempts, errors=res.feed_errors,
                sources=res.feeds_checked, failed_sources=res.feeds_failed)
    (out / f"{stamp}.md").write_text(md)
    (out / "LATEST.md").write_text(md)
    payload = report.model_dump()
    payload["provider"] = res.provider            # which provider answered the scout turn
    payload["provider_attempts"] = res.attempts   # every provider tried, in order
    payload.update(feed_errors=res.feed_errors, feeds_checked=res.feeds_checked,
                   feeds_failed=res.feeds_failed, feed_outage=res.feed_outage)
    (out / f"{stamp}.json").write_text(json.dumps(payload, indent=2) + "\n")
    if not a.no_verify:
        (out / f"{stamp}-verify.json").write_text(records_json(res.verifications) + "\n")
    if not a.no_mark_seen:
        for c in res.report.campaigns:
            tools.mark_seen(c.code)
    print(md)
    print(f"[scout] session={res.session_id} stats={json.dumps(res.stats)}", file=sys.stderr)
    for r in res.verifications:
        print(f"[verify] {r.code} {r.original_verdict} -> {r.final_verdict} ({r.status}) {r.reason}"
              + (f" error={r.error}" if r.error and r.error != r.reason else ""), file=sys.stderr)
    if res.feed_outage:
        print(f"[scout] FEED OUTAGE: no exchange feed could be read ({len(res.feed_errors)} error(s)); "
              f"the brief says so; exit {EXIT_FEED_OUTAGE}", file=sys.stderr)
        return EXIT_FEED_OUTAGE
    return 0


if __name__ == "__main__":
    sys.exit(main())
