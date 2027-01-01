"""Unified low-latency decision model for turn routing, filler control, confirmation,
farewell/escalation detection, turn-end checking, and model tiering.

Design:
  1. Deterministic fast-path runs first (0 ms, ₹0) for obvious social turns,
     bare yes/no confirmations, and incomplete phone-number utterances.
  2. For ambiguous turns, ONE compact JSON classification call runs in parallel
     with (or before) the main LLM using a fast small model:
       - Gemini: gemini-2.5-flash-lite (thinking_budget=0) — best for Indic codemix
       - Groq:   llama-3.1-8b-instant — fastest raw speed for English/Hinglish
  3. Graceful fallback: on timeout, missing key, or invalid JSON, returns
     route="other" so the full node tool list and normal flow always continue safely.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass

from loguru import logger

from backend.nodes.confirmation import NO_WORDS, is_yes
from backend.nodes.filler import instant_social_reply, is_farewell, should_skip_filler

VALID_ROUTES = (
    "faq",
    "identify",
    "slots",
    "book",
    "reschedule",
    "cancel",
    "callback",
    "social",
    "escalate",
    "other",
)

# Exact minimal tools per route (used when pruning schemas for lower tokens & fewer errors).
ROUTE_TOOLS: dict[str, tuple[str, ...]] = {
    "faq": (),
    "social": (),
    "identify": ("identify_patient", "register_patient"),
    "slots": ("list_available_slots", "list_available_doctors"),
    "book": ("book_appointment", "list_available_slots"),
    "reschedule": ("reschedule_appointment", "list_available_slots"),
    "cancel": ("cancel_appointment", "cancel_all_appointments"),
    "callback": ("request_callback",),
    "escalate": ("escalate_to_human", "request_callback"),
}

# Filler category (matching backend/nodes/filler.py LINES keys) per route.
ROUTE_FILLER_KIND: dict[str, str] = {
    "identify": "patient",
    "slots": "availability",
    "book": "book",
    "reschedule": "reschedule",
    "cancel": "cancel",
    "callback": "callback",
}

# Phrases indicating the caller is clearly still mid-sentence.
_INCOMPLETE_ENDINGS = (
    "my number is",
    "phone number is",
    "call me at",
    "i want to",
    "can you",
    "please",
    "uh",
    "um",
    "and",
    "with",
    "for",
    "at",
    "on",
)


@dataclass
class TurnDecision:
    route: str = "other"
    confirm: str = "none"  # confirm | reject | modify | none
    farewell: bool = False
    escalate: bool = False
    turn_complete: bool = True
    complexity: str = "complex"  # simple | complex
    source: str = "fallback"  # fast_path | llm | fallback
    latency_ms: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def is_decision_enabled() -> bool:
    setting = os.getenv("DECISION_MODEL", "on").strip().lower()
    if setting in ("off", "0", "false", "no"):
        return False
    return bool(
        os.getenv("GEMINI_API_KEY")
        or os.getenv("GOOGLE_API_KEY")
        or os.getenv("GROQ_API_KEY")
    )


def is_likely_incomplete(user_text: str) -> bool:
    """Fast heuristic: True when the caller paused mid-sentence or mid-phone-number."""
    text = (user_text or "").strip().lower()
    if not text:
        return False
    # Partial digit run (1–9 digits, not yet a 10-digit Indian phone number).
    digits = re.sub(r"\D", "", text)
    if 1 <= len(digits) < 10 and len(text.split()) <= 6:
        return True
    cleaned = re.sub(r"[.,!?।॥;:\"'’]+$", "", text).strip()
    return any(cleaned.endswith(end) for end in _INCOMPLETE_ENDINGS)


def tools_for_route(
    route: str,
    default_names: tuple[str, ...] | list[str],
    capability_overrides: dict[str, str] | None = None,
) -> tuple[str, ...]:
    """Return the capability-scoped tools for a route, intersecting with the agent's scoped tools.

    Never drops tools to an empty set on an actionable route by accident: if a route would
    produce an empty set for an agent that has tools, keep the agent's full scoped set and warn.
    """
    from backend.services.tool_registry import ROUTE_CAPABILITIES, get_tool_capability

    defaults = tuple(default_names)
    if not defaults or route not in ROUTE_CAPABILITIES:
        return defaults
    wanted_caps = set(ROUTE_CAPABILITIES[route])
    if not wanted_caps:
        return ()
    matched = tuple(
        name for name in defaults if get_tool_capability(name, capability_overrides) in wanted_caps
    )
    if not matched:
        logger.warning(
            "Capability route '{}' matched 0 tools from {}; keeping full scoped tool set.",
            route,
            defaults,
        )
        return defaults
    return matched


def filler_kind_for_route(route: str) -> str:
    return ROUTE_FILLER_KIND.get(route, "")


def _is_no(text: str) -> bool:
    words = re.findall(r"[^\s,.;:!?\"()\-]+", (text or "").lower())
    return any(word in NO_WORDS for word in words)


def fast_path_decision(user_text: str, last_bot_reply: str = "") -> TurnDecision | None:
    """Zero-latency deterministic decision for unambiguous turns."""
    text = (user_text or "").strip()
    if not text:
        return None
    if is_farewell(text):
        return TurnDecision(
            route="social",
            confirm="none",
            farewell=True,
            complexity="simple",
            source="fast_path",
        )
    if is_yes(text):
        lowered = (last_bot_reply or "").lower()
        route = "other"
        if any(w in lowered for w in ("book", "reserve", "schedule")):
            route = "book"
        elif any(w in lowered for w in ("cancel",)):
            route = "cancel"
        elif any(w in lowered for w in ("reschedule", "move", "change")):
            route = "reschedule"
        return TurnDecision(
            route=route,
            confirm="confirm",
            complexity="simple",
            source="fast_path",
        )
    if _is_no(text) and len(text.split()) <= 3:
        return TurnDecision(
            route="other",
            confirm="reject",
            complexity="simple",
            source="fast_path",
        )
    if instant_social_reply(text, last_bot_reply=last_bot_reply):
        return TurnDecision(
            route="social",
            confirm="none",
            farewell=False,
            complexity="simple",
            source="fast_path",
        )
    if should_skip_filler(text):
        return TurnDecision(
            route="social",
            confirm="none",
            complexity="simple",
            source="fast_path",
        )
    if is_likely_incomplete(text):
        return TurnDecision(
            route="other",
            turn_complete=False,
            complexity="simple",
            source="fast_path",
        )
    return None


def _parse_decision_json(raw: str, latency_ms: int) -> TurnDecision:
    text = (raw or "").strip()
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return TurnDecision(source="fallback", latency_ms=latency_ms)
    data = json.loads(match.group(0))
    route = str(data.get("route", "other")).strip().lower()
    if route not in VALID_ROUTES:
        route = "other"
    confirm = str(data.get("confirm", "none")).strip().lower()
    if confirm not in ("confirm", "reject", "modify", "none"):
        confirm = "none"
    complexity = str(data.get("complexity", "complex")).strip().lower()
    if complexity not in ("simple", "complex"):
        complexity = "simple" if route in ("faq", "social") else "complex"
    return TurnDecision(
        route=route,
        confirm=confirm,
        farewell=bool(data.get("farewell", False)) and "?" not in text,
        escalate=bool(data.get("escalate", False)) or route == "escalate",
        turn_complete=bool(data.get("turn_complete", True)),
        complexity=complexity,
        source="llm",
        latency_ms=latency_ms,
    )


_DECISION_PROMPT = """Classify the caller's latest message for a hospital voice receptionist.
Return ONLY valid JSON with these exact keys:
{"route":"faq|identify|slots|book|reschedule|cancel|callback|social|escalate|other","confirm":"confirm|reject|modify|none","farewell":false,"escalate":false,"turn_complete":true,"complexity":"simple|complex"}

Rules:
- farewell=true ONLY if caller is clearly ending the call (even in Hindi/Telugu/codemix).
- escalate=true if caller wants a human/staff/manager or is frustrated.
- route=faq for hospital hours, address, fees, insurance, policies (no DB tool needed).
- route=social for greetings, thanks, wishes, goodbyes.
- turn_complete=false if caller stopped mid-sentence or mid-phone-number.
- complexity=simple for greetings, FAQ, single confirmations; complex for multi-step/mixed requests."""

_gemini_client = None


def _get_gemini_client():
    global _gemini_client
    if _gemini_client is None:
        api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not api_key:
            return None
        from google import genai

        _gemini_client = genai.Client(api_key=api_key)
    return _gemini_client


async def _call_gemini_decision(prompt: str) -> str:
    from google.genai import types

    client = _get_gemini_client()
    if client is None:
        return ""
    model = os.getenv("GEMINI_DECISION_MODEL", "gemini-2.5-flash-lite")
    response = await client.aio.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.0,
            max_output_tokens=48,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        ),
    )
    return response.text or ""


async def _call_groq_decision(prompt: str) -> str:
    import aiohttp

    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return ""
    model = os.getenv("GROQ_DECISION_MODEL", "llama-3.1-8b-instant")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "max_tokens": 48,
        "response_format": {"type": "json_object"},
    }
    timeout = aiohttp.ClientTimeout(total=1.5)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        ) as resp:
            if resp.status != 200:
                return ""
            data = await resp.json()
            return data["choices"][0]["message"]["content"] or ""


async def classify_turn(
    user_text: str,
    last_bot_reply: str = "",
    has_patient_id: bool = False,
) -> TurnDecision:
    """Classify the caller turn using fast-path first, then one tiny JSON decision call."""
    fast = fast_path_decision(user_text, last_bot_reply)
    if fast is not None:
        return fast

    if not is_decision_enabled():
        return TurnDecision(source="fallback")

    provider = os.getenv("DECISION_PROVIDER", "").strip().lower()
    if not provider:
        provider = "gemini" if (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")) else "groq"

    prompt = (
        f"{_DECISION_PROMPT}\n\n"
        f"Patient identified: {has_patient_id}\n"
        f"Bot last said: {(last_bot_reply or '')[-160:]}\n"
        f"Caller said: {user_text}"
    )

    started = time.perf_counter()
    try:
        if provider == "groq":
            raw = await _call_groq_decision(prompt)
        else:
            raw = await _call_gemini_decision(prompt)
            if not raw and os.getenv("GROQ_API_KEY"):
                raw = await _call_groq_decision(prompt)
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        return _parse_decision_json(raw, elapsed_ms)
    except Exception as error:  # noqa: BLE001 - decision model must never break a live call
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        logger.debug("Decision model skipped ({!r})", error)
        return TurnDecision(source="fallback", latency_ms=elapsed_ms)
