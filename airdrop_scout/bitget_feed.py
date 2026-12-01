"""Bitget announcement feed (public, no key).

List: GET https://api.bitget.com/api/v2/public/annoucements (sic: Bitget's own
spelling) with language=en_US, newest first, `limit` at most 10 (11+ answers
code 40017), older pages via cursor=<last annId>. The documented
annType=trading_competitions_promotions answered an empty list on 2026-12-01,
so the scout pages through every type and keeps the campaign-like ones.
Detail: the article page (annUrl) is server-rendered; its body sits in the
element marked data-article-content="true".

Read-only: nothing here touches an account, a wallet or places a trade.
"""
from __future__ import annotations

import re
import time
import urllib.request
from typing import Any, Callable

from .binance_feed import _get_json, classify
from .html_text import block_text, meta_content

EXCHANGE = "bitget"
API = "https://api.bitget.com/api/v2/public/annoucements?language=en_US&limit=10"
LINK = "https://www.bitget.com/support/articles/{}"
# Kept: news, listings and promotions. Dropped: maintenance, delistings, product parameter changes.
KEEP_TYPES = {"latest_news", "coin_listings", "trading_competitions_promotions"}
# "spot copy trade now supports X/USDT" posts are filed as coin_listings/copy_trading: never campaigns.
DROP_SUBTYPES = {"copy_trading"}
MAX_PAGES = 10
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}

Opener = Callable[[str], Any]


def get_html(url: str, retries: int = 1, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers=UA)
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if attempt == retries:
                raise
            time.sleep(2)


def scan(days: int, opener: Opener = _get_json, now: float | None = None,
         pause: float = 0.3) -> tuple[list[dict], list[str]]:
    now = time.time() if now is None else now
    cutoff = (now - days * 86400) * 1000
    rows, errors, seen, cursor = [], [], set(), None
    try:
        for _ in range(MAX_PAGES):
            payload = opener(API + (f"&cursor={cursor}" if cursor else ""))
            if str(payload.get("code")) != "00000":
                raise RuntimeError(f"code {payload.get('code')}: {payload.get('msg')}")
            data = payload.get("data") or []
            if not data:
                break
            for a in data:
                t = int(a.get("cTime") or 0)
                if t < cutoff or a["annId"] in seen or a.get("annType") not in KEEP_TYPES \
                        or a.get("annSubType") in DROP_SUBTYPES:
                    continue
                seen.add(a["annId"])
                rows.append({
                    "exchange": EXCHANGE,
                    "code": f"{EXCHANGE}:{a['annId']}",
                    "title": a.get("annTitle", ""),
                    "catalog": f"{a.get('annType', '')}/{a.get('annSubType', '')}",
                    "released_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t / 1000)),
                    "keyword_hint": classify(a.get("annTitle", "")),
                    "url": LINK.format(a["annId"]),
                })
            if int(data[-1].get("cTime") or 0) < cutoff:
                break
            cursor = data[-1]["annId"]
            if pause:
                time.sleep(pause)
    except Exception as e:  # a failing exchange must not kill the scan
        errors.append(f"Bitget: {e}")
    return rows, errors


_ID_RE = re.compile(r"(?:bitget:|/articles/)(\d{6,})")


def extract_id(url_or_code: str) -> str:
    m = _ID_RE.search((url_or_code or "").strip().lower())
    if not m:
        raise ValueError(f"no Bitget article id found in {url_or_code!r}")
    return m.group(1)


def fetch_detail(url_or_code: str, html_opener: Callable[[str], str] = get_html) -> dict:
    aid = extract_id(url_or_code)
    page = html_opener(LINK.format(aid))
    text = block_text(page, attr="data-article-content", value="true")
    if not text:
        raise LookupError(f"Bitget article {aid} had no readable body (page layout changed?)")
    title = meta_content(page, "og:title").removesuffix(" | Bitget Support Center")
    m = re.search(r'"showTime":"(\d{12,})"', page)
    published = time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(m.group(1)) / 1000)) if m else ""
    return {"exchange": EXCHANGE, "code": f"{EXCHANGE}:{aid}", "title": title, "url": LINK.format(aid),
            "published_utc": published, "catalog": "", "text": text}
