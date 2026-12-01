"""Which country the user's campaigns must be open to.

SCOUT_COUNTRY (or `--country`) names one country, for example `Nigeria`.
Unset or empty means global: no country rule at all, so region limits are
reported as information but never make a campaign a SKIP on their own.
With a country set, a campaign is SKIP only when it excludes that country
(or a group that clearly contains it).
"""
from __future__ import annotations

import os
import re

ENV = "SCOUT_COUNTRY"
_GLOBAL_WORDS = {"", "global", "any", "all", "none", "worldwide"}


def country(env: dict | None = None) -> str:
    """The chosen country in title case, or '' for global."""
    env = os.environ if env is None else env
    raw = re.sub(r"\s+", " ", (env.get(ENV) or "")).strip()
    if raw.lower() in _GLOBAL_WORDS:
        return ""
    if not re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,60}", raw):
        raise ValueError(f"{ENV}={raw!r} is not a country name (letters, spaces, . ' - only)")
    return " ".join(w[:1].upper() + w[1:] for w in raw.split(" "))


def label(env: dict | None = None) -> str:
    return country(env) or "global"


def profile_line(env: dict | None = None) -> str:
    """One line for the prompts describing the country rule."""
    c = country(env)
    if c:
        return (f"lives in {c}; a campaign that excludes {c} (or a group that clearly contains it) "
                f"is SKIP")
    return ("no country restriction (global): region limits are reported in red_flags but never "
            "make a campaign SKIP on their own")


def region_rule(env: dict | None = None) -> str:
    """How the model fills the `region` field."""
    c = country(env)
    if c:
        return (f'region = "excluded" only if {c} (or a group that clearly contains it) is listed as '
                f'restricted; "unclear" if restricted regions are mentioned but not named; '
                f'"available" if explicitly open or no restriction is stated.')
    return ('region = "available" if no region restriction is stated or it is open worldwide; '
            '"unclear" if some regions are restricted (name them in red_flags). Never use '
            '"excluded" and never SKIP for region alone.')


def mentions(text: str, env: dict | None = None) -> bool | None:
    """Does the text name the chosen country? None in global mode."""
    c = country(env)
    if not c:
        return None
    return re.search(r"\b" + re.escape(c) + r"\b", text or "", re.I) is not None
