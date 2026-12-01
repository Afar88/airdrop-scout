"""Plain text from a server-rendered announcement page (OKX, Bitget, KuCoin).

Stdlib only (html.parser). `block_text(html, attr, value)` finds the first
element carrying that attribute (or the first <article> when attr is None) and
returns its text with block tags as newlines and table cells as ` | `, the same
shape binance_feed.flatten_body produces from Binance's JSON rich text.
"""
from __future__ import annotations

import html as _html
import re
from html.parser import HTMLParser

_BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "br", "div", "ul", "ol",
          "table", "section", "article", "header", "footer"}
_SKIP = {"script", "style", "svg", "noscript", "button", "nav"}
_VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "col", "area", "base", "embed"}


class _Grab(HTMLParser):
    def __init__(self, tag: str | None, attr: str | None, value: str | None):
        super().__init__(convert_charrefs=True)
        self.want_tag, self.want_attr, self.want_value = tag, attr, value
        self.depth = 0          # >0 while inside the wanted element
        self.skip = 0           # >0 while inside script/style/... inside it
        self.done = False
        self.out: list[str] = []

    def _match(self, tag: str, attrs: list) -> bool:
        if self.want_tag and tag != self.want_tag:
            return False
        if self.want_attr:
            return any(k == self.want_attr and (self.want_value is None or v == self.want_value)
                       for k, v in attrs)
        return True

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        if self.depth == 0:
            if self._match(tag, attrs) and tag not in _VOID:
                self.depth = 1
            return
        if tag in _VOID:
            if tag == "br":
                self.out.append("\n")
            return
        self.depth += 1
        if tag in _SKIP or self.skip:
            self.skip += 1

    def handle_endtag(self, tag):
        if self.done or self.depth == 0 or tag in _VOID:
            return
        self.depth -= 1
        if self.skip:
            self.skip -= 1
            return
        if tag in ("td", "th"):
            self.out.append(" | ")
        elif tag in _BLOCK:
            self.out.append("\n")
        if self.depth == 0:
            self.done = True

    def handle_data(self, data):
        if self.depth and not self.skip and not self.done:
            self.out.append(data)


def block_text(page: str, *, tag: str | None = None, attr: str | None = None,
               value: str | None = None) -> str:
    """Text of the first matching element, or '' when none is found."""
    p = _Grab(tag, attr, value)
    p.feed(page or "")
    p.close()
    return tidy("".join(p.out))


def tidy(text: str) -> str:
    text = _html.unescape(text).replace("\xa0", " ").replace("\u200b", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def meta_content(page: str, prop: str) -> str:
    m = re.search(r'<meta[^>]+(?:property|name)="%s"[^>]+content="([^"]*)"' % re.escape(prop), page or "")
    return _html.unescape(m.group(1)).strip() if m else ""
