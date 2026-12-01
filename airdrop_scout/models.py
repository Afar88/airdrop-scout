"""Typed output the agent must return (validated by OpenMinion's output_type)."""
from __future__ import annotations

import json
import re
from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


class CampaignVerdict(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    code: str = Field(description="Campaign code exactly as list_recent_campaigns gave it "
                                   "(Binance 32-character code, okx:<slug>, bitget:<id> or kucoin:<id>)")
    exchange: Literal["binance", "okx", "bitget", "kucoin"] = Field("binance", description="Exchange running the campaign")
    title: str
    url: str
    verdict: Literal["DO_IT", "MAYBE", "SKIP"] = Field(
        description="DO_IT only if free or under $1, no trading volume, and the chosen country (if any) is not excluded")
    est_cost_usd: Optional[float] = Field(None, description="Minimum money the user must put in; 0 if free; null if unknown")
    needs_trading_volume: bool
    # Access for the chosen country (SCOUT_COUNTRY); "nigeria" is still accepted from older briefs.
    region: Literal["available", "excluded", "unclear"] = Field(
        validation_alias=AliasChoices("region", "nigeria"),
        description="Open to the chosen country? Global mode: available or unclear only")
    steps: list[str] = Field(default_factory=list, description="Short imperative steps to participate")
    reward: str = Field("", description="Reward pool / per-user reward as stated")
    deadline_utc: str = Field("", description="Campaign end as 'YYYY-MM-DD HH:MM' UTC, or '' if not stated")
    red_flags: list[str] = Field(default_factory=list)
    reason: str = Field(description="One sentence explaining the verdict")


class ScoutReport(BaseModel):
    summary: str = Field(description="Two sentences max: what is worth doing today")
    campaigns: list[CampaignVerdict]


def schema_hint() -> str:
    """Compact JSON schema to paste into the instructions.

    OpenMinion 0.1.10 validates `output_type` *after* the reply; it does not
    send the schema to the model, so the prompt has to carry it."""
    return json.dumps(ScoutReport.model_json_schema(), separators=(",", ":"))


_CHECK_ASPECTS = ("cost", "trading_volume", "kyc", "region", "nigeria", "deadline", "other")


class VerifierCheck(BaseModel):
    aspect: Literal["cost", "trading_volume", "kyc", "region", "nigeria", "deadline", "other"]
    ok: bool = Field(description="true if this aspect fits the user's rules")
    note: str = Field("", description="Short note quoting the announcement")

    @field_validator("aspect", mode="before")
    @classmethod
    def _tolerant_aspect(cls, v):
        """Small models sometimes copy the prompt's "cost|trading_volume|..." placeholder into
        aspect (seen on Cortensor Portal oss-20b, 2026-12-01). Keep the first valid name, else
        "other", so one bad label doesn't throw away an otherwise valid verdict."""
        if isinstance(v, str):
            t = v.strip().lower()
            if t in _CHECK_ASPECTS:
                return t
            for part in re.split(r"[|,/ ]+", t):
                if part in _CHECK_ASPECTS:
                    return part
            return "other"
        return v


class Verification(BaseModel):
    """Typed output of the verifier subagent (one campaign)."""
    code: str = Field(description="32-character Binance article code that was checked")
    action: Literal["confirm", "downgrade"]
    final_verdict: Literal["DO_IT", "MAYBE", "SKIP"]
    reason: str = Field(description="One sentence: why confirmed or downgraded")
    checks: list[VerifierCheck] = Field(default_factory=list)


def verification_schema_hint() -> str:
    return json.dumps(Verification.model_json_schema(), separators=(",", ":"))
