"""OpenMinion tools exposed to the Airdrop Scout agent.

Each function is a normal Python function decorated with the public
`openminion.tool` decorator, so it can be (a) handed to `Agent(tools=[...])`
and (b) called directly in tests and in --dry-run mode.

Tools return small dicts shaped for OpenMinion's tool-message compaction
(0.1.10, modules/brain/constants.py): every string is cut at 1200 chars and
every list/dict at 16 items/keys before the model sees it. So announcement text
is returned as <=1100-char chunks (max 14) and campaign lists are paged (15 per
call). Returning one big JSON string would be cut to its first 1200 chars
(WHAT_WE_LEARNED.md, finding 4).

NOTE: this module deliberately does NOT use `from __future__ import annotations`.
In openminion 0.1.10 `@tool` builds its argument model from raw (string)
annotations, so `Annotated[...]` under PEP 563 fails at run time with
"class-not-fully-defined" (see WHAT_WE_LEARNED.md, finding 1). Fixed upstream
(openminion#383), but kept this way so the module works on either version.

Since openminion ~0.1.2x a plain `@tool` is classified as a local WRITE with
unknown reversibility and the default action policy asks for confirmation
before it runs (with no approval_callback the turn ends on the confirmation
prompt). The three read-only lookups are therefore declared
`@tool(min_scope="READ_ONLY", idempotent=True)`, the decorator's documented
form for read-only lookups. `mark_seen` stays a write: the app calls it itself.
"""

import re
from typing import Annotated

from pydantic import Field

from openminion import tool

from . import binance_feed, bitget_feed, feeds
from . import region
from .memory import SeenStore
from .timeutil import find_utc_times

# Module-level seams so tests can swap the network opener and the seen-store.
OPENER = binance_feed._get_json        # JSON APIs (Binance, OKX, Bitget, KuCoin lists; Binance detail)
HTML_OPENER = bitget_feed.get_html     # server-rendered OKX / Bitget / KuCoin article pages
SEEN = SeenStore()


class FeedLog:
    """What list_recent_campaigns saw during one run: every feed error (deduplicated, in order) and
    which exchanges could be read. The agent calls the tool itself, so the app reads this afterwards
    to show source errors in the brief (agent.run_scout resets it at the start of each run)."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.errors: list[str] = []
        self.status: dict[str, str] = {}      # exchange -> "ok" | "failed"

    def record(self, exchanges: list[str], errors: list[str], failed: list[str]) -> None:
        for e in errors:
            if e not in self.errors:
                self.errors.append(e)
        for name in exchanges:
            if name in failed:
                self.status.setdefault(name, "failed")
            else:
                self.status[name] = "ok"      # one good read beats an earlier failure

    @property
    def failed(self) -> list[str]:
        return [n for n, st in self.status.items() if st == "failed"]

    @property
    def sources(self) -> list[str]:
        return list(self.status)

    @property
    def outage(self) -> bool:
        """True when no exchange at all could be read."""
        return bool(self.status) and all(st == "failed" for st in self.status.values())

    def as_dict(self) -> dict:
        return {"feed_errors": list(self.errors), "feeds_checked": self.sources,
                "feeds_failed": self.failed, "feed_outage": self.outage}


FEED_LOG = FeedLog()

MAX_DAYS = 14
DEFAULT_MAX_CHARS = 8000
PAGE = 15            # < 16-item list limit
CHUNK = 1100         # < 1200-char string limit
MAX_CHUNKS = 14      # < 16-item list limit

_ELIGIBILITY_RE = re.compile(
    r"restricted|not eligible|ineligible|exclud|jurisdiction|region|country|countries"
    r"|kyc|verified|verification|minimum|at least|trading volume|deposit|net purchase|hold",
    re.I,
)


def chunk_text(text: str, size: int = CHUNK, max_chunks: int = MAX_CHUNKS) -> list[str]:
    """Split on line boundaries into <=size pieces (hard-split very long lines)."""
    chunks, cur = [], ""
    for line in (text or "").splitlines():
        while len(line) > size:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) + 1 > size:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)
    return chunks[:max_chunks]


@tool(min_scope="READ_ONLY", idempotent=True)
def list_recent_campaigns(
    days: Annotated[int, Field(description="Look-back window in days (1-14).")] = 2,
    offset: Annotated[int, Field(description="Paging offset; use next_offset from the previous call.")] = 0,
    exchange: Annotated[str, Field(description="'all' (default) or one of binance, okx, bitget, kucoin.")] = "all",
) -> dict:
    """List campaign announcements from Binance (Latest Activities, Airdrop, New Listings),
    OKX, Bitget and KuCoin released in the last `days` days, newest first, 15 per page. Each item
    has exchange, code (pass it to fetch_campaign_details), title, url, catalog,
    released_utc, keyword_hint (FREE/CHEAP/PAID/OTHER, a title-keyword guess only) and
    seen (true if an earlier daily brief covered it). per_exchange counts items by
    exchange. If next_offset is not null, call again with offset=next_offset."""
    days = max(1, min(int(days), MAX_DAYS))
    offset = max(0, int(offset))
    names = feeds.enabled()
    ex = (exchange or "all").strip().lower()
    if ex not in ("", "all"):
        if ex not in feeds.FEEDS:
            return {"error": f"unknown exchange {exchange!r}; use all, " + ", ".join(feeds.FEEDS)}
        names = [ex]
    failed: list[str] = []
    rows, errors, counts = feeds.scan(days, opener=OPENER, exchanges=names, failed=failed)
    FEED_LOG.record(names, errors, failed)
    seen = set(SEEN.load())
    page = rows[offset:offset + PAGE]
    for r in page:
        r["seen"] = r["code"] in seen
    nxt = offset + PAGE if offset + PAGE < len(rows) else None
    return {"days": days, "total": len(rows), "offset": offset, "next_offset": nxt,
            "per_exchange": counts, "campaigns": page, "errors": errors, "failed_exchanges": failed}


def eligibility_lines(text: str, limit: int = 16) -> list[str]:
    """Lines anywhere in the announcement that talk about regions, KYC,
    minimums, holding, deposits or trading volume (often buried in the T&Cs)."""
    out = []
    c = region.country()
    country = re.compile(r"\b" + re.escape(c) + r"\b", re.I) if c else None
    for line in (text or "").splitlines():
        line = line.strip()
        if line and (_ELIGIBILITY_RE.search(line) or (country and country.search(line))) \
                and line not in out:
            out.append(line[:400])
        if len(out) >= limit:
            break
    return out


@tool(min_scope="READ_ONLY", idempotent=True)
def fetch_campaign_details(
    url_or_code: Annotated[str, Field(description="The campaign code from list_recent_campaigns (Binance 32-character code, okx:<slug>, bitget:<id>, kucoin:<id>) or the announcement URL.")],
    max_chars: Annotated[int, Field(description="Max characters of announcement text to return (500-15000).")] = DEFAULT_MAX_CHARS,
) -> dict:
    """Fetch one Binance, OKX, Bitget or KuCoin announcement. Returns exchange, title, url, text_chunks (the
    announcement as plain-text pieces, in order), every '(UTC)' timestamp found
    with its WAT (Africa/Lagos, UTC+1) equivalent, eligibility_lines (region/KYC/
    minimum/holding/volume lines from anywhere in the text), country (the user's country from
    SCOUT_COUNTRY, '' = global) and mentions_country (null in global mode)."""
    try:
        d = feeds.fetch_detail(url_or_code, opener=OPENER, html_opener=HTML_OPENER)
    except (ValueError, LookupError) as e:
        return {"error": str(e)}
    except Exception as e:  # network / HTTP error on one page: report it, do not crash the turn
        return {"error": f"{feeds.exchange_of(url_or_code)} fetch failed: {e}"[:300]}
    text = d.pop("text")
    max_chars = max(500, min(int(max_chars), CHUNK * MAX_CHUNKS))
    d.update({
        "text_chunks": chunk_text(text[:max_chars]),
        "truncated": len(text) > max_chars,
        "full_length": len(text),
        "times": find_utc_times(text)[:16],
        "eligibility_lines": eligibility_lines(text, limit=16),
        "country": region.country(),
        "mentions_country": region.mentions(text),
    })
    return d


@tool(min_scope="READ_ONLY", idempotent=True)
def check_seen(code: Annotated[str, Field(description="Campaign code from list_recent_campaigns.")]) -> dict:
    """Return whether this campaign was already covered by an earlier daily brief."""
    return {"code": code, "seen": SEEN.has(code)}


@tool
def mark_seen(code: Annotated[str, Field(description="Campaign code from list_recent_campaigns.")]) -> dict:
    """Remember that this campaign was covered, so later briefs skip it."""
    return {"code": code, "added": SEEN.add(code)}


AGENT_TOOLS = [list_recent_campaigns, fetch_campaign_details, check_seen]
