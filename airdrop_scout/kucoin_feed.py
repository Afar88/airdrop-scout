"""KuCoin announcement feed (public, no key).

List: GET https://api.kucoin.com/api/v3/announcements?annType=activities&lang=en_US
(documented public endpoint, newest first, `pageSize` up to 50, older pages via
currentPage=N; the response carries totalPage). With no startTime it answers
roughly the last month of "activities" (10 items on 2026-12-01). Each item has
annId, annTitle, annType (a list such as ["latest-announcements", "activities"]),
annDesc, annUrl and cTime (ms).
Detail: the announcement page (annUrl) is server-rendered; the body is the
<article>. The id-to-URL map is not derivable (URLs are title slugs), so codes
seen in a scan are remembered, and an unknown `kucoin:<annId>` is looked up by
re-reading the list.

Read-only: nothing here touches an account, a wallet or places a trade.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable

from .binance_feed import _get_json, classify
from .bitget_feed import get_html
from .html_text import block_text, meta_content

EXCHANGE = "kucoin"
API = "https://api.kucoin.com/api/v3/announcements?annType=activities&lang=en_US&pageSize=20"
MAX_PAGES = 3

Opener = Callable[[str], Any]

# annId -> (annUrl, cTime ms), filled by scan() so fetch_detail can find the page.
_KNOWN: dict[str, tuple[str, int]] = {}


def _rows_from(payload: dict) -> tuple[list[dict], int]:
    if str(payload.get("code")) != "200000":
        raise RuntimeError(f"code {payload.get('code')}: {payload.get('msg')}")
    data = payload.get("data") or {}
    return data.get("items") or [], int(data.get("totalPage") or 1)


def scan(days: int, opener: Opener = _get_json, now: float | None = None,
         pause: float = 0.3) -> tuple[list[dict], list[str]]:
    now = time.time() if now is None else now
    cutoff = (now - days * 86400) * 1000
    rows, errors, seen = [], [], set()
    try:
        for page in range(1, MAX_PAGES + 1):
            items, total = _rows_from(opener(API + f"&currentPage={page}"))
            for a in items:
                aid, t = str(a.get("annId")), int(a.get("cTime") or 0)
                if a.get("annUrl"):
                    _KNOWN[aid] = (a["annUrl"], t)
                if t < cutoff or aid in seen:
                    continue
                seen.add(aid)
                types = a.get("annType") or []
                rows.append({
                    "exchange": EXCHANGE,
                    "code": f"{EXCHANGE}:{aid}",
                    "title": a.get("annTitle", ""),
                    "catalog": "/".join(types) if isinstance(types, list) else str(types),
                    "released_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t / 1000)),
                    "keyword_hint": classify(a.get("annTitle", "")),
                    "url": a.get("annUrl", ""),
                })
            if not items or int(items[-1].get("cTime") or 0) < cutoff or page >= total:
                break
            if pause:
                time.sleep(pause)
    except Exception as e:  # a failing exchange must not kill the scan
        errors.append(f"KuCoin: {e}")
    return rows, errors


_CODE_RE = re.compile(r"^kucoin:(\d{3,})$")


def resolve(url_or_code: str, opener: Opener = _get_json) -> tuple[str, str, int]:
    """(annId or '', url, cTime ms or 0) from 'kucoin:<annId>' or a KuCoin announcement URL."""
    v = (url_or_code or "").strip()
    m = _CODE_RE.match(v.lower())
    if m:
        aid = m.group(1)
        if aid not in _KNOWN:
            for page in range(1, MAX_PAGES + 1):
                items, total = _rows_from(opener(API + f"&currentPage={page}"))
                for a in items:
                    if a.get("annUrl"):
                        _KNOWN[str(a.get("annId"))] = (a["annUrl"], int(a.get("cTime") or 0))
                if aid in _KNOWN or page >= total:
                    break
        if aid not in _KNOWN:
            raise LookupError(f"KuCoin announcement {aid} is not in the current activities list; pass its URL")
        url, t = _KNOWN[aid]
        return aid, url, t
    if not re.match(r"^https://(www\.)?kucoin\.com/announcement/[A-Za-z0-9-]+", v):
        raise ValueError(f"not a KuCoin announcement: {url_or_code!r}")
    for aid, (url, t) in _KNOWN.items():
        if url.split("?")[0] == v.split("?")[0]:
            return aid, url, t
    return "", v, 0


def fetch_detail(url_or_code: str, html_opener: Callable[[str], str] = get_html,
                 opener: Opener = _get_json) -> dict:
    aid, url, t = resolve(url_or_code, opener)
    page = html_opener(url)
    text = block_text(page, tag="article")
    if not text:
        raise LookupError(f"KuCoin announcement {aid or url} had no readable body (page layout changed?)")
    title = re.sub(r"\s*\|\s*KuCoin\s*$", "", meta_content(page, "og:title") or "")
    slug = url.split("/announcement/")[-1].split("?")[0].lower()
    return {"exchange": EXCHANGE, "code": f"{EXCHANGE}:{aid}" if aid else f"{EXCHANGE}:{slug}",
            "title": title, "url": url,
            "published_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t / 1000)) if t else "",
            "catalog": "", "text": text}
