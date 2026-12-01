"""UTC -> WAT helpers. Binance writes times as `YYYY-MM-DD HH:MM (UTC)`; OKX and
Bitget often write `(UTC+8)`, which find_utc_times converts to UTC first."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

WAT = ZoneInfo("Africa/Lagos")  # UTC+1 all year, no DST

_UTC_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{1,2}:\d{2})(?::\d{2})?\s*\(?UTC"
                     r"(?:\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?)?\)?")


def utc_to_wat(value: str) -> str:
    """'2026-11-20 00:00' or '2026-11-20 00:00 (UTC)' -> '2026-11-20 01:00 WAT'.

    Returns '' for empty/unknown input instead of guessing.
    """
    value = (value or "").strip()
    if not value or value.lower() in {"unknown", "none", "n/a", "-"}:
        return ""
    m = re.search(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}))?", value)
    if not m:
        return ""
    day, hm = m.group(1), m.group(2) or "00:00"
    dt = datetime.strptime(f"{day} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    return dt.astimezone(WAT).strftime("%Y-%m-%d %H:%M WAT")


def find_utc_times(text: str) -> list[dict]:
    """Every explicit `(UTC)` timestamp in an announcement, with its WAT value."""
    seen, out = set(), []
    for m in _UTC_RE.finditer(text or ""):
        h, mi = m.group(2).split(":")
        dt = datetime.strptime(f"{m.group(1)} {int(h):02d}:{mi}", "%Y-%m-%d %H:%M")
        if m.group(3):  # "(UTC+8)": local = UTC + offset, so UTC = local - offset
            off = timedelta(hours=int(m.group(4)), minutes=int(m.group(5) or 0))
            dt = dt - off if m.group(3) == "+" else dt + off
        utc = dt.strftime("%Y-%m-%d %H:%M")
        if utc in seen:
            continue
        seen.add(utc)
        out.append({"utc": utc, "wat": utc_to_wat(utc)})
    return out
