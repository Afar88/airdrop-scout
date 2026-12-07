#!/usr/bin/env python3
"""Send today's Airdrop Scout brief to Telegram (stdlib only).

Runs after the daily job's commit step. Needs both env vars, else it exits 0
silently:
  TELEGRAM_BOT_TOKEN   bot token from @BotFather (repo secret)
  TELEGRAM_CHAT_ID     the chat/user/channel id to post to (repo secret)
Optional:
  SCOUT_MODE           agent | tools-only | tools-only-fallback | feeds-outage (daily_run.sh output)
  SCOUT_BRIEFS_DIR     default <repo>/briefs
  SCOUT_DATE           YYYY-MM-DD (default: today in WAT)

Reads briefs/<date>.json (agent run) or briefs/dry-run-<date>.json (tools-only)
and posts a short plain-text summary: campaigns found per exchange, every DO IT
item (name, what to do, reward, deadline in WAT, link), MAYBE and skipped counts,
and the mode (AI, AI via the NEAR AI fallback, or tools-only). Messages are
split under 4000 characters (Telegram's limit is 4096).

Never fails the workflow: any Telegram/network error prints a ::warning:: and
exits 0. The token is never printed.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LIMIT = 4000
API = "https://api.telegram.org/bot{token}/sendMessage"
EXCHANGE_LABEL = {"binance": "Binance", "okx": "OKX", "bitget": "Bitget", "kucoin": "KuCoin"}
WAT = timezone(timedelta(hours=1))  # Africa/Lagos, no DST


def today_wat() -> str:
    return datetime.now(WAT).strftime("%Y-%m-%d")


def load_brief(briefs: Path, date: str) -> tuple[dict | None, str]:
    for name, kind in ((f"{date}.json", "agent"), (f"dry-run-{date}.json", "tools-only")):
        p = briefs / name
        if p.is_file():
            try:
                return json.loads(p.read_text()), kind
            except ValueError:
                pass
    return None, ""


def utc_to_wat(value: str) -> str:
    try:
        from airdrop_scout.timeutil import utc_to_wat as conv
        return conv(value) or "not stated"
    except Exception:
        return value or "not stated"


def mode_line(data: dict, kind: str, mode_env: str) -> str:
    provider = str(data.get("provider") or "")
    if kind == "tools-only" or mode_env.startswith("tools-only"):
        why = " (AI run failed, fallback brief)" if mode_env == "tools-only-fallback" else ""
        return f"Mode: tools-only, no AI{why}"
    if provider.startswith("near-ai"):
        return f"Mode: AI via NEAR AI fallback ({provider.split(':', 1)[-1]})"
    return f"Mode: AI ({provider.split(':', 1)[-1] or 'model'})" if provider else "Mode: AI"


def summarize(data: dict, kind: str, date: str, mode_env: str = "") -> str:
    camps = data.get("campaigns") or []
    # tools-only JSON carries per_exchange (incl. zeros); the agent report is counted here
    counts: dict[str, int] = {k: 0 for k in (data.get("per_exchange") or {})}
    for c in camps:
        ex = c.get("exchange") or "binance"
        counts[ex] = counts.get(ex, 0) + 1
    by = {v: [c for c in camps if c.get("verdict") == v] for v in ("DO_IT", "MAYBE", "SKIP")}
    found = ", ".join(f"{EXCHANGE_LABEL.get(k, k)} {v}" for k, v in sorted(counts.items())) or "none"
    lines = [f"Airdrop Scout - {date}", mode_line(data, kind, mode_env),
             f"Found: {found} ({len(camps)} total)", ""]
    if data.get("feed_outage"):
        lines += [f"FEED OUTAGE: no exchange feed could be read ({len(data.get('feed_errors') or [])} "
                  "error(s)). This is not a quiet day; check the exchanges yourself.", ""]
    elif data.get("feeds_failed"):
        lines += ["Could not read: " + ", ".join(EXCHANGE_LABEL.get(k, k) for k in data["feeds_failed"]), ""]
    if by["DO_IT"]:
        lines.append(f"DO IT ({len(by['DO_IT'])}):")
        for i, c in enumerate(by["DO_IT"], 1):
            ex = EXCHANGE_LABEL.get(c.get("exchange") or "binance", c.get("exchange"))
            lines.append(f"{i}. {c.get('title', '').strip()} [{ex}]")
            steps = [s.strip() for s in c.get("steps") or [] if s.strip()]
            lines.append("   Do: " + ("; ".join(steps) if steps else "see the announcement"))
            lines.append(f"   Reward: {c.get('reward') or 'not stated'}")
            lines.append(f"   Deadline: {utc_to_wat(c.get('deadline_utc') or '')}")
            lines.append(f"   {c.get('url', '')}")
        lines.append("")
    else:
        lines += ["DO IT: none today.", ""]
    if by["MAYBE"]:
        lines.append(f"MAYBE ({len(by['MAYBE'])}): check these yourself")
        for c in by["MAYBE"][:5]:
            lines.append(f"- {c.get('title', '').strip()} {c.get('url', '')}")
        if len(by["MAYBE"]) > 5:
            lines.append(f"- and {len(by['MAYBE']) - 5} more in the brief")
        lines.append("")
    lines.append(f"Skipped: {len(by['SKIP'])}")
    lines.append("Read-only scout. Not financial advice.")
    return "\n".join(lines).strip()


def split(text: str, limit: int = LIMIT) -> list[str]:
    """Split on line boundaries into pieces of at most `limit` characters."""
    parts, cur = [], ""
    for line in text.splitlines():
        while len(line) > limit:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(line[:limit])
            line = line[limit:]
        if cur and len(cur) + 1 + len(line) > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


def send(token: str, chat_id: str, text: str, opener=urllib.request.urlopen, timeout: int = 20) -> None:
    body = urllib.parse.urlencode({"chat_id": chat_id, "text": text,
                                   "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(API.format(token=token), data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with opener(req, timeout=timeout) as r:
        payload = json.loads(r.read().decode() or "{}")
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram answered ok=false: {payload.get('description', '')}"[:200])


def main(env: dict | None = None, opener=urllib.request.urlopen) -> int:
    env = dict(os.environ if env is None else env)
    token, chat = (env.get("TELEGRAM_BOT_TOKEN") or "").strip(), (env.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat:
        return 0  # not configured: skip silently
    date = env.get("SCOUT_DATE") or today_wat()
    data, kind = load_brief(Path(env.get("SCOUT_BRIEFS_DIR") or ROOT / "briefs"), date)
    if data is None:
        print(f"::warning::Telegram: no brief JSON for {date}; nothing sent.")
        return 0
    parts = split(summarize(data, kind, date, env.get("SCOUT_MODE", "")))
    for i, part in enumerate(parts, 1):
        try:
            send(token, chat, part, opener=opener)
        except Exception as e:  # never fail the workflow on Telegram
            msg = str(e).replace(token, "***")
            print(f"::warning::Telegram send failed (part {i}/{len(parts)}): {type(e).__name__}: {msg}"[:400])
            return 0
    print(f"Telegram: sent {len(parts)} message(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
