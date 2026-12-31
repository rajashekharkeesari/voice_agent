"""Chat models used by the agents.

Choose the models in backend/.env:

    # Primary model
    LLM_PROVIDER = groq                    # groq | gemini | custom | openai
    LLM_MODEL    = openai/gpt-oss-120b
    GROQ_API_KEY = ...
    GROQ_REASONING_EFFORT = low            # gpt-oss: low | medium | high (low = fastest)

    # Optional fallback, used when the primary model fails (quota, outage...)
    LLM_FALLBACK_PROVIDER = gemini
    LLM_FALLBACK_MODEL    = gemini-3.5-flash-lite
    GEMINI_API_KEY = ...

    # Requests per minute the primary model allows (default 15 when Gemini is
    # primary, the free tier limit; otherwise 0 = no limit). Above it, turns go
    # to the fallback. A 429 from the primary also sends turns to the fallback.
    LLM_REQUESTS_PER_MINUTE = 0

    # Longest reply in tokens (replies are short; this stops a runaway answer).
    LLM_MAX_TOKENS = 300

    # With a fallback model: wait this long (seconds) for Gemini's FIRST token,
    # then let the fallback answer that request. 0 = wait as long as Gemini needs.
    GEMINI_FIRST_TOKEN_SECONDS = 5
    GEMINI_MAX_RETRIES = 1                 # 1 = no retries

    # Gemini prefix cache for the fixed prompt + tools (see prompt_cache.py).
    # Needs a paid key; on the free tier it switches itself off.
    GEMINI_PROMPT_CACHE = on               # on | off
    GEMINI_CACHE_TTL_SECONDS = 900

Providers:
    groq    Groq (OpenAI-compatible API). Needs GROQ_API_KEY. The model must support
            tool calling. Optional: GROQ_REASONING_EFFORT for reasoning models.
    gemini  Google Gemini. Needs GEMINI_API_KEY.
    custom  Any other OpenAI-compatible server (Ollama, vLLM...).
            Needs LLM_BASE_URL and LLM_API_KEY.
            Optional: LLM_REASONING_EFFORT (e.g. "none" to turn off thinking).
    openai  OpenAI. Needs OPENAI_API_KEY.

All models stream, so the reply can be spoken while it is being written and
the time to the first token (TTFT) can be measured.
Models are created on first use, so importing this module never needs a key.
"""

import os
import warnings
from pathlib import Path

from dotenv import load_dotenv

from backend.LLM.prompt_cache import PromptCache
from backend.LLM.rate_limit import RateLimitGuard

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

# With a prefix cache LangChain leaves the system prompt and tools out of the
# request on purpose (they are in the cache), and warns every time. Expected here.
warnings.filterwarnings("ignore", message=r"`cached_content` is set")

_primary_llm = None
_simple_llm = None
_fallback_llm = None
_prompt_cache = None  # PromptCache, False when not used, None before the first call

# Requests per minute the primary model allows. The Gemini free tier allows 15.
# Set LLM_REQUESTS_PER_MINUTE=0 for no limit (for example a paid key).
_default_limit = "15" if os.getenv("LLM_PROVIDER", "").strip().lower() == "gemini" else "0"
rate_limit_guard = RateLimitGuard(int(os.getenv("LLM_REQUESTS_PER_MINUTE", _default_limit)))


def _max_tokens() -> int:
    return int(os.getenv("LLM_MAX_TOKENS", "120"))


def _build_gemini(model: str, temperature: float, is_fallback: bool = False):
    from backend.LLM.gemini_model import GeminiWithFirstTokenLimit

    # Thinking makes replies slow, so keep it as low as possible for voice.
    # Gemini 3 models use thinking_level, Gemini 2 models use thinking_budget.
    if model.startswith("gemini-2"):
        thinking = {"thinking_budget": int(os.getenv("GEMINI_THINKING_BUDGET", "0"))}
    else:
        thinking = {"thinking_level": os.getenv("GEMINI_THINKING_LEVEL", "minimal")}

    return GeminiWithFirstTokenLimit(
        model=model,
        temperature=temperature,
        max_output_tokens=_max_tokens(),
        # Streamed, so the reply can go to text to speech while it is written,
        # and the time to the first token (TTFT) can be measured.
        streaming=True,
        google_api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"),
        **thinking,
        # As the fallback, Gemini is the last model: it must not give up early.
        **({} if is_fallback else _gemini_limits()),
    )


def _gemini_limits() -> dict:
    """How long a voice call waits for Gemini before the fallback model answers.

    Gemini's answer time varies: median 1.3 s, but 4-10 s on a few requests
    (measured on the same prompt). By default the client also retries up to 6
    times with waits in between, which adds to that. With a fallback model
    configured, a request that has produced nothing within
    GEMINI_FIRST_TOKEN_SECONDS (default 5) is dropped and not retried: the
    fallback answers it. See gemini_model.py. Only when Gemini is the primary model.
    Without a fallback there is nobody to hand over to, so the defaults stay.
    """
    if not os.getenv("LLM_FALLBACK_PROVIDER", "").strip():
        return {}
    wait = float(os.getenv("GEMINI_FIRST_TOKEN_SECONDS", "5"))
    if wait <= 0:
        return {}
    return {"first_token_timeout": wait, "max_retries": int(os.getenv("GEMINI_MAX_RETRIES", "1"))}


def _build_custom(model: str, temperature: float, is_fallback: bool = False):
    from langchain_openai import ChatOpenAI

    reasoning_effort = os.getenv("LLM_REASONING_EFFORT")
    return ChatOpenAI(
        model=model,
        temperature=temperature,
        max_tokens=_max_tokens(),
        streaming=True,
        stream_usage=True,  # without it a streamed answer reports no tokens, so the cost panel shows 0
        base_url=os.getenv("LLM_BASE_URL"),
        api_key=os.getenv("LLM_API_KEY") or "not-needed",
        extra_body={"reasoning_effort": reasoning_effort} if reasoning_effort else None,
    )


GROQ_BASE_URL = "https://api.groq.com/openai/v1"


def _build_groq(model: str, temperature: float, is_fallback: bool = False):
    from langchain_openai import ChatOpenAI

    # Only reasoning models (e.g. openai/gpt-oss-*, qwen3) accept reasoning_effort; others refuse it.
    reasoning_effort = os.getenv("GROQ_REASONING_EFFORT", "").strip()
    has_fallback = bool(os.getenv("LLM_FALLBACK_PROVIDER", "").strip()) and not is_fallback
    return ChatOpenAI(
        model=model,
        temperature=temperature,
        # Reasoning models count their thinking in max_tokens: with 300, gpt-oss once thought
        # through all of it and wrote no reply. The prompt keeps the spoken reply short.
        max_tokens=int(os.getenv("GROQ_MAX_TOKENS", "1024")),
        streaming=True,
        stream_usage=True,  # token counts for the cost panel
        base_url=GROQ_BASE_URL,
        api_key=os.getenv("GROQ_API_KEY"),
        # No retries when there is a fallback: on a 429 the client waited 12-25 s for Groq;
        # now the fallback answers at once.
        max_retries=0 if has_fallback else 2,
        timeout=float(os.getenv("GROQ_TIMEOUT_SECONDS", "3.0")),
        extra_body={"reasoning_effort": reasoning_effort} if reasoning_effort else None,
    )


def _build_openai(model: str, temperature: float, is_fallback: bool = False):
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model,
        temperature=temperature,
        max_tokens=_max_tokens(),
        streaming=True,
        stream_usage=True,
        api_key=os.getenv("OPENAI_API_KEY"),
    )


PROVIDERS = {
    "groq": _build_groq,
    "gemini": _build_gemini,
    "custom": _build_custom,
    "openai": _build_openai,
}


def _build_llm(provider: str, model: str | None, is_fallback: bool = False):
    provider = provider.strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(
            f"Unknown LLM provider '{provider}'. Use one of: {', '.join(PROVIDERS)}."
        )
    model = model or os.getenv("LLM_MODEL", "gpt-4o-mini")
    temperature = float(os.getenv("LLM_TEMPERATURE", "0.3"))
    return PROVIDERS[provider](model, temperature, is_fallback)


def get_llm():
    """The primary chat model (LLM_PROVIDER / LLM_MODEL)."""
    global _primary_llm
    if _primary_llm is None:
        _primary_llm = _build_llm(os.getenv("LLM_PROVIDER", "openai"), os.getenv("LLM_MODEL"))
        _primary_llm.callbacks = [rate_limit_guard]  # counts requests, notices 429 errors
    return _primary_llm


def get_fallback_llm():
    """The fallback chat model, or None if LLM_FALLBACK_PROVIDER is not set."""
    global _fallback_llm
    provider = os.getenv("LLM_FALLBACK_PROVIDER", "").strip()
    if not provider:
        return None
    if _fallback_llm is None:
        _fallback_llm = _build_llm(provider, os.getenv("LLM_FALLBACK_MODEL"), is_fallback=True)
    return _fallback_llm


def get_prompt_cache():
    """The Gemini prefix cache (see prompt_cache.py), or None.

    Only for the gemini provider. Set GEMINI_PROMPT_CACHE=off to never try it.
    """
    global _prompt_cache
    if _prompt_cache is None:
        provider = os.getenv("LLM_PROVIDER", "").strip().lower()
        wanted = os.getenv("GEMINI_PROMPT_CACHE", "on").strip().lower() != "off"
        if provider != "gemini" or not wanted:
            _prompt_cache = False
        else:
            from google import genai

            client = genai.Client(api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
            _prompt_cache = PromptCache(os.getenv("LLM_MODEL", "gemini-3.5-flash-lite"), client)
    return _prompt_cache or None


def get_simple_llm():
    """Fast/cheap tier model for simple turns (LLM_SIMPLE_PROVIDER / LLM_SIMPLE_MODEL).

    Falls back to the primary model when no simple tier is configured.
    """
    global _simple_llm
    model = os.getenv("LLM_SIMPLE_MODEL", "").strip()
    provider = os.getenv("LLM_SIMPLE_PROVIDER", os.getenv("LLM_PROVIDER", "openai")).strip()
    if not model:
        return get_llm()
    if _simple_llm is None:
        _simple_llm = _build_llm(provider, model)
    return _simple_llm


def get_agent_model(cached_content: str | None = None, tier: str = "complex"):
    """The model to use for this turn.

    - tier="simple": routes simple FAQ/greeting/confirmation turns to a faster cheaper
      model when LLM_SIMPLE_MODEL is configured.
    - Primary model with the fallback behind it: if one request fails, only that
      request is retried on the fallback. Tools that already ran are not run again.
    - Fallback model alone while the primary is at its rate limit, so we don't
      send a request that would fail.
    - cached_content: a Gemini prefix cache holding the system prompt and tools.
      Only the primary uses it; the fallback still gets the full prompt.
    """
    if tier == "simple" and not cached_content and os.getenv("LLM_SIMPLE_MODEL", "").strip():
        simple = get_simple_llm()
        fallback = get_fallback_llm()
        return simple.with_fallbacks([fallback]) if fallback else simple
    primary, fallback = get_llm(), get_fallback_llm()
    if cached_content:
        primary = primary.model_copy(update={"cached_content": cached_content})
    if fallback is None:
        return primary
    if not rate_limit_guard.is_available():
        return fallback
    return primary.with_fallbacks([fallback])
