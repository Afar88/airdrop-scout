"""One campaign feed per exchange, behind one interface.

Each feed module has scan(days, opener, now) -> (rows, errors) and
fetch_detail(url_or_code, ...) -> dict. Rows share one shape:
exchange, code, title, catalog, released_utc, keyword_hint, url.

Codes are unique across exchanges and are also the seen.json keys:
  binance  the bare 32-hex article code (unchanged, so old seen.json files still match)
  okx      "okx:<help-article-slug>"
  bitget   "bitget:<annId>"
  kucoin   "kucoin:<annId>"

Bybit is not here: its public API (api.bybit.com/v5/announcements/index) and
every mirror domain tried answer 403 "CloudFront ... block access from your
country" to this sandbox and to US-hosted runners (WHAT_WE_LEARNED.md).

SCOUT_EXCHANGES (default "binance,okx,bitget,kucoin") picks which feeds run.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable

from . import binance_feed, bitget_feed, kucoin_feed, okx_feed

FEEDS = {"binance": binance_feed, "okx": okx_feed, "bitget": bitget_feed, "kucoin": kucoin_feed}
DEFAULT = "binance,okx,bitget,kucoin"


def enabled(env: dict | None = None) -> list[str]:
    env = os.environ if env is None else env
    names = [n.strip().lower() for n in (env.get("SCOUT_EXCHANGES") or DEFAULT).split(",") if n.strip()]
    bad = [n for n in names if n not in FEEDS]
    if bad:
        raise ValueError(f"SCOUT_EXCHANGES has unknown exchange(s) {bad}; pick from {sorted(FEEDS)}")
    return names or ["binance"]


def exchange_of(url_or_code: str) -> str:
    v = (url_or_code or "").strip().lower()
    if v.startswith("okx:") or re.search(r"\bokx\.", v):
        return "okx"
    if v.startswith("bitget:") or "bitget." in v:
        return "bitget"
    if v.startswith("kucoin:") or "kucoin." in v:
        return "kucoin"
    return "binance"


def scan(days: int, *, opener: Callable[[str], Any], exchanges: list[str],
         now: float | None = None, failed: list[str] | None = None) -> tuple[list[dict], list[str], dict[str, int]]:
    """Rows from every exchange in `exchanges`, newest first. When `failed` is a list, the names
    of exchanges that could not be read (no rows AND at least one error) are appended to it."""
    rows, errors, counts = [], [], {}
    for name in exchanges:
        kw = {"opener": opener}
        if now is not None:
            kw["now"] = now
        r, e = FEEDS[name].scan(days, **kw)
        for row in r:
            row.setdefault("exchange", name)
        rows += r
        errors += e
        counts[name] = len(r)
        if failed is not None and e and not r:
            failed.append(name)
    rows.sort(key=lambda r: r["released_utc"], reverse=True)
    return rows, errors, counts


def fetch_detail(url_or_code: str, *, opener: Callable[[str], Any],
                 html_opener: Callable[[str], str]) -> dict:
    name = exchange_of(url_or_code)
    if name == "binance":
        return binance_feed.fetch_detail(url_or_code, opener=opener)
    if name == "kucoin":
        return kucoin_feed.fetch_detail(url_or_code, html_opener=html_opener, opener=opener)
    return FEEDS[name].fetch_detail(url_or_code, html_opener=html_opener)
