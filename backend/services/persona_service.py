"""Persona & voice style configuration, validation, enforcement, and preview (Step 6)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

ALLOWED_TONES = frozenset({"warm", "professional", "friendly", "calm", "crisp"})
ALLOWED_FORMALITY = frozenset({"formal", "neutral", "casual"})
ALLOWED_VERBOSITY = frozenset({"brief", "normal"})
ALLOWED_PACE = frozenset({"slow", "normal", "fast"})
ALLOWED_CONFIRM_STYLE = frozenset({"explicit", "light"})
ALLOWED_FILLER_SETS = frozenset({"clinical", "retail", "support", "neutral"})
ALLOWED_LANGUAGE_MIX = frozenset({"keep_english_terms", "translate"})


@dataclass(frozen=True)
class PersonaConfig:
    tone: str = "warm"
    formality: str = "formal"
    verbosity: str = "brief"
    max_reply_chars: int = 220
    pace: str = "normal"
    confirm_style: str = "explicit"
    filler_set: str = "clinical"
    voice: str = "Avinash"
    tts_speed: float = 1.0
    greeting: str = ""
    language_mix: str = "keep_english_terms"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_PERSONAS: dict[str, PersonaConfig] = {
    "hospital": PersonaConfig("warm", "formal", "brief", 220, "normal", "explicit", "clinical", "Avinash", 1.0, "", "keep_english_terms"),
    "clinic": PersonaConfig("warm", "formal", "brief", 220, "normal", "explicit", "clinical", "Avinash", 1.0, "", "keep_english_terms"),
    "dental": PersonaConfig("warm", "formal", "brief", 220, "normal", "explicit", "clinical", "Avinash", 1.0, "", "keep_english_terms"),
    "diagnostic_lab": PersonaConfig("professional", "formal", "brief", 220, "normal", "explicit", "clinical", "Avinash", 1.0, "", "keep_english_terms"),
    "salon": PersonaConfig("friendly", "casual", "brief", 200, "normal", "light", "retail", "Avinash", 1.05, "", "keep_english_terms"),
    "real_estate": PersonaConfig("friendly", "neutral", "normal", 280, "normal", "explicit", "retail", "Avinash", 1.0, "", "keep_english_terms"),
    "customer_support": PersonaConfig("calm", "neutral", "brief", 220, "normal", "explicit", "support", "Avinash", 0.98, "", "keep_english_terms"),
    "service_desk": PersonaConfig("professional", "neutral", "brief", 220, "normal", "explicit", "neutral", "Avinash", 1.0, "", "keep_english_terms"),
}


def get_persona(business_type: str, overrides: dict[str, Any] | None = None) -> PersonaConfig:
    """Return validated PersonaConfig merging template defaults with agent overrides."""
    base = DEFAULT_PERSONAS.get((business_type or "service_desk").strip().lower(), DEFAULT_PERSONAS["service_desk"])
    if not overrides:
        return base
    merged = base.to_dict()
    for k, v in overrides.items():
        if k in merged and v not in (None, ""):
            merged[k] = v
    return validate_persona(merged)


def validate_persona(data: dict[str, Any]) -> PersonaConfig:
    tone = str(data.get("tone", "warm")).strip().lower()
    if tone not in ALLOWED_TONES:
        raise ValueError(f"persona.tone must be one of {sorted(ALLOWED_TONES)}")
    formality = str(data.get("formality", "neutral")).strip().lower()
    if formality not in ALLOWED_FORMALITY:
        raise ValueError(f"persona.formality must be one of {sorted(ALLOWED_FORMALITY)}")
    verbosity = str(data.get("verbosity", "brief")).strip().lower()
    if verbosity not in ALLOWED_VERBOSITY:
        raise ValueError(f"persona.verbosity must be one of {sorted(ALLOWED_VERBOSITY)}")
    pace = str(data.get("pace", "normal")).strip().lower()
    if pace not in ALLOWED_PACE:
        raise ValueError(f"persona.pace must be one of {sorted(ALLOWED_PACE)}")
    confirm_style = str(data.get("confirm_style", "explicit")).strip().lower()
    if confirm_style not in ALLOWED_CONFIRM_STYLE:
        raise ValueError(f"persona.confirm_style must be one of {sorted(ALLOWED_CONFIRM_STYLE)}")
    filler_set = str(data.get("filler_set", "neutral")).strip().lower()
    if filler_set not in ALLOWED_FILLER_SETS:
        raise ValueError(f"persona.filler_set must be one of {sorted(ALLOWED_FILLER_SETS)}")
    language_mix = str(data.get("language_mix", "keep_english_terms")).strip().lower()
    if language_mix not in ALLOWED_LANGUAGE_MIX:
        raise ValueError(f"persona.language_mix must be one of {sorted(ALLOWED_LANGUAGE_MIX)}")
    max_chars = max(80, min(600, int(data.get("max_reply_chars", 220))))
    tts_speed = max(0.75, min(1.35, float(data.get("tts_speed", 1.0))))
    return PersonaConfig(
        tone=tone,
        formality=formality,
        verbosity=verbosity,
        max_reply_chars=max_chars,
        pace=pace,
        confirm_style=confirm_style,
        filler_set=filler_set,
        voice=str(data.get("voice") or "Avinash").strip()[:40],
        tts_speed=round(tts_speed, 2),
        greeting=str(data.get("greeting") or "").strip()[:240],
        language_mix=language_mix,
    )


def build_style_block(persona: PersonaConfig) -> str:
    """Compact 4-line voice style block injected into prompt block 3."""
    len_hint = "1 short sentence" if persona.verbosity == "brief" else "1-2 clear sentences"
    mix_hint = (
        "Keep common English terms natural when speaking Hindi or Telugu."
        if persona.language_mix == "keep_english_terms"
        else "Translate all terms cleanly into the caller's language."
    )
    return (
        "## Voice Style\n"
        f"- Tone: {persona.tone}, {persona.formality}, {persona.pace} pace.\n"
        f"- Length: {len_hint} (hard cap {persona.max_reply_chars} characters).\n"
        f"- Confirmations: {persona.confirm_style}. {mix_hint}"
    )


def enforce_max_chars(text: str, max_chars: int) -> str:
    """Enforce persona max_reply_chars in code (cuts cleanly at word boundary)."""
    clean = (text or "").strip()
    if len(clean) <= max_chars:
        return clean
    clipped = clean[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return clipped if clipped else clean[:max_chars]


def render_persona_preview(business_name: str, agent_name: str, business_type: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Render greeting and 3 sample replies so a tenant can preview tone before going live."""
    persona = get_persona(business_type, overrides)
    greeting = persona.greeting or (
        f"Hi! Welcome to {business_name}, I'm {agent_name}. How can I help?"
        if persona.formality == "casual"
        else f"Hello! Thank you for calling {business_name}. I'm {agent_name}. How may I help you today?"
    )
    empathy = "I understand how frustrating that must be. " if persona.tone == "calm" else ""
    samples = [
        enforce_max_chars(f"Sure, I can check that for you right away.", persona.max_reply_chars),
        enforce_max_chars(f"{empathy}Could you please share your 10-digit phone number?", persona.max_reply_chars),
        enforce_max_chars(
            "Just to confirm, shall I go ahead and save that for you?"
            if persona.confirm_style == "explicit"
            else "Sounds good — shall I confirm?",
            persona.max_reply_chars,
        ),
    ]
    return {"persona": persona.to_dict(), "greeting": enforce_max_chars(greeting, persona.max_reply_chars), "samples": samples}
