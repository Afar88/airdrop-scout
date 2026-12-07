"""Provider-agnostic OpenMinion config, generated from environment variables.

We write a project-local agents.json and hand it to `Agent(config_path=...)`,
so the user's ~/.openminion config is never touched. The provider blocks below
mirror what `openminion setup --provider <id> --model <model> --no-chat`
writes in openminion 0.1.10 and again in 0.1.22 (checked by running setup in an
isolated OPENMINION_HOME; 0.1.22 stores the same values per agent under
`model_connections`, and this top-level `providers` form still loads), trimmed to the documented fields: provider, model,
api_key_env, base_url, timeout_seconds.

Env:
  SCOUT_PROVIDER   openrouter | openai | ollama | cortensor-portal | echo
                   (default: first one whose key is present, else echo)
  SCOUT_MODEL      model id override (defaults below match the setup presets)
  OPENROUTER_API_KEY / OPENAI_API_KEY / CORTENSOR_API_KEY
  OLLAMA_BASE_URL  default http://127.0.0.1:11434
  SCOUT_BASE_URL   optional endpoint override (any OpenAI-compatible URL; used by tests)

Fallback (NEAR AI Cloud, OpenAI-compatible, see fallback_choice):
  NEAR_AI_API_KEY  enables one retry on NEAR AI Cloud when the primary provider errors
  NEAR_AI_MODEL    default openai/gpt-4.1-mini (non-reasoning, fast tool calls; z-ai/glm-5.3-flash
                   is cheaper but its scout turn did not finish in 300 s on 2026-12-01)
  NEAR_AI_BASE_URL default https://cloud-api.near.ai/v1 (used by tests)
  SCOUT_FALLBACK   set to 0 to turn the fallback off

Verifier on another provider (see verifier_choice):
  SCOUT_VERIFIER_PROVIDER  run the verifier subagents on this preset instead of the scout's,
                           e.g. cortensor-portal (needs CORTENSOR_API_KEY); empty = same as scout
  SCOUT_VERIFIER_MODEL     model id for it (default: the preset's; Portal: gemma4)
  CORTENSOR_BASE_URL       Portal endpoint override (default https://api.cortensor.app/v1; tests)
  SCOUT_VERIFIER_MODE      full | lite | auto (default auto = lite on cortensor-portal, else full).
                           lite: Python fetches and trims the announcement, the subagent gets no
                           tools, a short prompt and a small JSON answer, with a client timeout
                           under Portal's ~2-minute gateway limit (see verifier.verify_report).
  SCOUT_LITE_TIMEOUT       lite per-request client timeout in seconds (default 118)
  SCOUT_LITE_MAX_TOKENS    lite max_tokens per request (default 3000)
  SCOUT_LITE_EXCERPT_CHARS lite announcement excerpt cap in characters (default 600)
  SCOUT_LITE_TRANSPORT     direct (default: one plain OpenAI-compatible request, no OpenMinion
                           runtime) | sdk (openminion.subagent with tools=[])
  The lite defaults (oss-20b, direct, 600 chars, 3000 tokens, 118 s, SCOUT_LITE_REASONING=low) are
  the settings that passed 2 of 2 real Portal checks on 2026-12-06 (runs/2026-12-06-portal-rerun.log).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

AGENT_ID = "scout"

PRESETS: dict[str, dict] = {
    "openrouter": {
        "provider": "openrouter",
        "model": "openai/gpt-4.1-mini",
        "key_env": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1",
        "timeout_seconds": 120,
    },
    "openai": {
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "key_env": "OPENAI_API_KEY",
        "base_url": "https://api.openai.com/v1",
        "timeout_seconds": 120,
    },
    "ollama": {
        "provider": "ollama",
        "model": "llama3.1",
        "key_env": None,
        "base_url": "http://127.0.0.1:11434",
        "timeout_seconds": 300,
    },
    # Cortensor Portal is OpenAI-compatible: setup maps it onto the `openai`
    # provider block with Cortensor's base URL, CORTENSOR_API_KEY and a long
    # request timeout (480 s in 0.1.10).
    "cortensor-portal": {
        "provider": "openai",
        "model": "oss-20b",
        "key_env": "CORTENSOR_API_KEY",
        "base_url": "https://api.cortensor.app/v1",
        "timeout_seconds": 480,
        "provider_identity": {
            "model_family": "oss",
            "service_vendor": "cortensor",
            "transport_adapter": "openai_chat",
            "wire_protocol_family": "openai_chat_completions",
        },
    },
    # NEAR AI Cloud is OpenAI-compatible (GET /v1/models, POST /v1/chat/completions,
    # Bearer key), so it rides the same `openai` provider block as Cortensor, only
    # with its own base URL and key env. Used as the fallback, or as SCOUT_PROVIDER=near-ai.
    "near-ai": {
        "provider": "openai",
        "model": "openai/gpt-4.1-mini",
        "key_env": "NEAR_AI_API_KEY",
        "base_url": "https://cloud-api.near.ai/v1",
        "timeout_seconds": 180,
        "model_env": "NEAR_AI_MODEL",
        "base_url_env": "NEAR_AI_BASE_URL",
    },
    "echo": {"provider": "echo", "model": "echo", "key_env": None},
}

AUTO_ORDER = ["cortensor-portal", "openrouter", "openai"]


@dataclass(frozen=True)
class ProviderChoice:
    preset: str
    provider: str
    model: str
    key_env: str | None

    @property
    def has_key(self) -> bool:
        return self.key_env is None or bool(os.environ.get(self.key_env))


def choose_provider(env: dict[str, str] | None = None) -> ProviderChoice:
    env = dict(os.environ if env is None else env)
    name = (env.get("SCOUT_PROVIDER") or "").strip().lower()
    if not name:
        name = next((p for p in AUTO_ORDER if env.get(PRESETS[p]["key_env"])), "echo")
    name = {"cortensor": "cortensor-portal", "near": "near-ai", "nearai": "near-ai"}.get(name, name)
    if name not in PRESETS:
        raise ValueError(f"SCOUT_PROVIDER={name!r} not supported; pick one of {sorted(PRESETS)}")
    return _preset_choice(name, env, model_override=env.get("SCOUT_MODEL"))


def _preset_choice(name: str, env: dict, model_override: str | None = None) -> ProviderChoice:
    p = PRESETS[name]
    model = model_override or (env.get(p["model_env"]) if p.get("model_env") else None) or p["model"]
    return ProviderChoice(name, p["provider"], model.strip(), p["key_env"])


FALLBACK_PRESET = "near-ai"

# Portal model for the verifier: oss-20b is the model that passed 2 of 2 real lite checks on
# 2026-12-06 (46 s, 65 s; runs/2026-12-06-portal-rerun.log). gemma4 and the earlier settings all
# timed out or failed on 2026-12-01; oss-120b is disabled on the hosted API (WHAT_WE_LEARNED.md §19-21).
VERIFIER_DEFAULT_MODEL = {"cortensor-portal": "oss-20b"}


def verifier_choice(primary: ProviderChoice, env: dict[str, str] | None = None) -> ProviderChoice | None:
    """The provider for the verifier subagents when SCOUT_VERIFIER_PROVIDER names one that differs
    from the scout's; None means the verifier runs on the scout's runtime as before. A preset whose
    key is missing is ignored (returns None) so the daily run never breaks on an unset secret."""
    env = dict(os.environ if env is None else env)
    name = (env.get("SCOUT_VERIFIER_PROVIDER") or "").strip().lower()
    name = {"cortensor": "cortensor-portal", "portal": "cortensor-portal", "near": "near-ai",
            "nearai": "near-ai"}.get(name, name)
    if not name or name in ("same", "scout"):
        return None
    if name not in PRESETS or name == "echo":
        raise ValueError(f"SCOUT_VERIFIER_PROVIDER={name!r} not supported; pick one of "
                         f"{sorted(p for p in PRESETS if p != 'echo')}")
    model = (env.get("SCOUT_VERIFIER_MODEL") or "").strip() or VERIFIER_DEFAULT_MODEL.get(name)
    choice = _preset_choice(name, env, model_override=model)
    key_env = PRESETS[name]["key_env"]
    if key_env and not env.get(key_env):
        return None
    if choice.preset == primary.preset and choice.model == primary.model:
        return None
    return choice


LITE_DEFAULT_TIMEOUT = 118      # seconds; Portal's gateway answers 504 at ~124-130 s
LITE_DEFAULT_MAX_TOKENS = 3000  # room for a reasoning model's thinking plus a ~600-char JSON reply
LITE_DEFAULT_EXCERPT_CHARS = 600
LITE_DEFAULT_TRANSPORT = "direct"  # the transport that passed on real Portal (2026-12-06)
LITE_AUTO_PRESETS = ("cortensor-portal",)


def verifier_mode(preset: str, env: dict[str, str] | None = None) -> str:
    """'lite' or 'full' for a verifier running on `preset` (SCOUT_VERIFIER_MODE, default auto)."""
    env = dict(os.environ if env is None else env)
    mode = (env.get("SCOUT_VERIFIER_MODE") or "auto").strip().lower()
    if mode in ("full", "lite"):
        return mode
    if mode != "auto":
        raise ValueError(f"SCOUT_VERIFIER_MODE={mode!r} not supported; pick full, lite or auto")
    return "lite" if preset in LITE_AUTO_PRESETS else "full"


def lite_excerpt_chars(env: dict[str, str] | None = None) -> int:
    env = dict(os.environ if env is None else env)
    return _positive(env, "SCOUT_LITE_EXCERPT_CHARS", LITE_DEFAULT_EXCERPT_CHARS)


def lite_transport(env: dict[str, str] | None = None) -> str:
    env = dict(os.environ if env is None else env)
    t = (env.get("SCOUT_LITE_TRANSPORT") or LITE_DEFAULT_TRANSPORT).strip().lower()
    if t not in ("sdk", "direct"):
        raise ValueError(f"SCOUT_LITE_TRANSPORT={t!r} not supported; pick sdk or direct")
    return t


def _positive(env: dict, key: str, default: int) -> int:
    try:
        v = int(float((env.get(key) or "").strip() or default))
    except ValueError:
        return default
    return v if v > 0 else default


def fallback_choice(primary: ProviderChoice, env: dict[str, str] | None = None) -> ProviderChoice | None:
    """The NEAR AI Cloud fallback for `primary`, or None when it cannot or should not run:
    NEAR_AI_API_KEY unset, SCOUT_FALLBACK=0, or the primary already is NEAR AI.
    SCOUT_MODEL is the primary's model id and is not applied here (NEAR_AI_MODEL is)."""
    env = dict(os.environ if env is None else env)
    if (env.get("SCOUT_FALLBACK") or "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    if primary.preset == FALLBACK_PRESET or not env.get(PRESETS[FALLBACK_PRESET]["key_env"]):
        return None
    return _preset_choice(FALLBACK_PRESET, env)


def build_config(choice: ProviderChoice, env: dict[str, str] | None = None, *, lite: bool = False) -> dict:
    """OpenMinion config for `choice`. lite=True (the lite verifier's own runtime) caps the
    per-request client timeout (SCOUT_LITE_TIMEOUT, default 118 s, never above the preset's) and
    sets max_tokens (SCOUT_LITE_MAX_TOKENS, default 3000), which the openai adapter sends when a
    request has none of its own."""
    env = dict(os.environ if env is None else env)
    p = PRESETS[choice.preset]
    agent = {
        "name": AGENT_ID,
        "provider": p["provider"],
        # Required since 0.1.10 (still set on 0.1.22): without a channel the gateway rejects the turn
        # with "inbound authenticity denied (reason=invalid_channel)".
        "default_channel": "console",
    }
    cfg: dict = {"default_agent": AGENT_ID, "agents": {AGENT_ID: agent}}
    # The scout keeps its own seen-store; OpenMinion long-term memory would add
    # an extra fact-extraction LLM call per turn (slow on Cortensor Portal).
    # Set SCOUT_OPENMINION_MEMORY=1 to turn it back on.
    runtime: dict = {"log_level": env.get("SCOUT_LOG_LEVEL", "WARNING")}
    if env.get("SCOUT_OPENMINION_MEMORY", "0") not in ("1", "true", "yes"):
        runtime["memory_enabled"] = False
    cfg["runtime"] = runtime
    if p["provider"] == "echo":
        return cfg
    block: dict = {"model": choice.model, "timeout_seconds": p["timeout_seconds"]}
    base_url = p["base_url"]
    if choice.preset == "ollama":
        base_url = env.get("OLLAMA_BASE_URL") or base_url
    if p.get("base_url_env"):
        base_url = env.get(p["base_url_env"]) or base_url
    elif choice.preset == "cortensor-portal" and env.get("CORTENSOR_BASE_URL"):
        base_url = env["CORTENSOR_BASE_URL"]       # used by tests; SCOUT_BASE_URL still works too
    elif env.get("SCOUT_BASE_URL"):
        base_url = env["SCOUT_BASE_URL"]
    base_url = base_url.rstrip("/")
    block["base_url"] = base_url
    if p["key_env"]:
        block["api_key_env"] = p["key_env"]
    if p.get("provider_identity"):
        block["provider_identity"] = dict(p["provider_identity"])
    if lite:
        block["timeout_seconds"] = min(p["timeout_seconds"],
                                       _positive(env, "SCOUT_LITE_TIMEOUT", LITE_DEFAULT_TIMEOUT))
        block["max_tokens"] = _positive(env, "SCOUT_LITE_MAX_TOKENS", LITE_DEFAULT_MAX_TOKENS)
    cfg["providers"] = {p["provider"]: block}
    return cfg


def write_config(choice: ProviderChoice, directory: Path | str, name: str = "agents.json",
                 *, lite: bool = False) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(build_config(choice, lite=lite), indent=2) + "\n")
    return path


def isolate_openminion_home(project_dir: Path | str) -> Path:
    """Point OpenMinion state at <project>/.openminion (documented env vars)."""
    home = Path(project_dir).resolve()
    os.environ.setdefault("OPENMINION_HOME", str(home))
    os.environ.setdefault("OPENMINION_DATA_ROOT", str(home / ".openminion"))
    return Path(os.environ["OPENMINION_DATA_ROOT"])
