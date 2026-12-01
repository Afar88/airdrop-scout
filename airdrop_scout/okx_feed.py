"""OKX announcement feed (public, no key).

List: GET https://www.okx.com/api/v5/support/announcements?page=N (documented
public endpoint, 20 per page, newest first; the response carries totalPage).
OKX serves the announcements of the site it routes the caller's IP to: from a
US IP (this sandbox, GitHub Actions runners) www.okx.com answers with OKX US
categories (`trading-updates-us-aus`, links under /en-us/help/) and the global
"Latest events" category is missing; the scan then adds a warning. Set
OKX_HOST (for example my.okx.com for EEA) to choose another site.
Detail: the help article page is server-rendered; the body is the <article>.
Page fetches are spaced out: the endpoint answers code 50011 "Too Many Requests"
on quick repeats.

Read-only: nothing here touches an account, a wallet or places a trade.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Callable

from .binance_feed import _get_json, classify
from .bitget_feed import get_html
from .html_text import block_text, meta_content

EXCHANGE = "okx"
# Housekeeping categories that are never campaigns.
DROP_TYPES = {"announcements-delistings", "announcements-api", "announcements-okb-buy-back-burn",
              "announcements-deposit-withdrawal-suspension-resumption"}
MAX_PAGES = 3

Opener = Callable[[str], Any]


def host() -> str:
    return (os.environ.get("OKX_HOST") or "www.okx.com").strip().rstrip("/")


def api(page: int) -> str:
    return f"https://{host()}/api/v5/support/announcements?page={page}"


def scan(days: int, opener: Opener = _get_json, now: float | None = None,
         pause: float = 1.2) -> tuple[list[dict], list[str]]:
    now = time.time() if now is None else now
    cutoff = (now - days * 86400) * 1000
    rows, errors, seen, us_site = [], [], set(), False
    try:
        for page in range(1, MAX_PAGES + 1):
            payload = opener(api(page))
            if str(payload.get("code")) != "0":
                raise RuntimeError(f"code {payload.get('code')}: {payload.get('msg')}")
            block = (payload.get("data") or [{}])[0]
            details = block.get("details") or []
            for a in details:
                us_site = us_site or a.get("annType", "").endswith("-us-aus") or "/en-us/" in a.get("url", "")
                t = int(a.get("pTime") or 0)
                if t < cutoff or a.get("annType") in DROP_TYPES:
                    continue
                code = f"{EXCHANGE}:{slug(a['url'])}"
                if code in seen:
                    continue
                seen.add(code)
                rows.append({
                    "exchange": EXCHANGE, "code": code, "title": a.get("title", ""),
                    "catalog": a.get("annType", ""),
                    "released_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t / 1000)),
                    "keyword_hint": classify(a.get("title", "")), "url": a["url"],
                })
            if not details or int(details[-1].get("pTime") or 0) < cutoff \
                    or page >= int(block.get("totalPage") or 1):
                break
            if pause:
                time.sleep(pause)
    except Exception as e:
        errors.append(f"OKX: {e}")
    if us_site:
        errors.append("OKX: this IP is served the OKX US site (no global 'Latest events'); "
                      "global campaigns need a non-US IP or OKX_HOST")
    return rows, errors


_SLUG_RE = re.compile(r"/help/([a-z0-9][a-z0-9-]*)")


def slug(url: str) -> str:
    m = _SLUG_RE.search(url or "")
    if not m:
        raise ValueError(f"no OKX help article in {url!r}")
    return m.group(1)


def extract_slug(url_or_code: str) -> tuple[str, str]:
    """('slug', 'url') from 'okx:<slug>' or an OKX help URL."""
    v = (url_or_code or "").strip()
    if v.lower().startswith("okx:"):
        s = v[4:].strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", s):
            raise ValueError(f"bad OKX code {url_or_code!r}")
        return s, f"https://{host()}/help/{s}"
    if "okx." not in v.lower():
        raise ValueError(f"not an OKX link: {url_or_code!r}")
    return slug(v), v


def fetch_detail(url_or_code: str, html_opener: Callable[[str], str] = get_html) -> dict:
    s, url = extract_slug(url_or_code)
    page = html_opener(url)
    text = block_text(page, tag="article")
    if not text:
        raise LookupError(f"OKX article {s} had no readable body (page layout changed?)")
    title = re.sub(r"\s*\|\s*OKX.*$", "", meta_content(page, "og:title") or "")
    return {"exchange": EXCHANGE, "code": f"{EXCHANGE}:{s}", "title": title, "url": url,
            "published_utc": "", "catalog": "", "text": text}
