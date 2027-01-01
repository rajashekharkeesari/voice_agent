"""Domain-neutral slot state layer (Step 3).

Keeps HospitalState and the `call_states` table 100% compatible while providing:
- Typed core fields (contact_id, contact_name, phone, intent, stage, language, ...).
- Per-template validated domain `slots` schema (unknown keys and wrong types rejected).
- Deterministic slot-filling order and missing-required-slot computation in code.
- Compact state rendering (only filled relevant slots + missing required slot prompt).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Bidirectional mapping between existing HospitalState/CallState columns and neutral core names.
LEGACY_TO_NEUTRAL: dict[str, str] = {
    "patient_id": "contact_id",
    "patient_name": "contact_name",
    "patient_phone_number": "phone",
    "call_type": "intent",
    "stage": "stage",
    "language": "language",
    "expected_answer_type": "expected_answer_type",
    "booking_status": "last_action",
    "offered": "offered",
}
NEUTRAL_TO_LEGACY: dict[str, str] = {v: k for k, v in LEGACY_TO_NEUTRAL.items()}

_TYPE_CHECKERS: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "int": (int,),
    "number": (int, float),
    "bool": (bool,),
    "list": (list,),
}


@dataclass(frozen=True)
class SlotSpec:
    name: str
    slot_type: str = "string"
    required: bool = False
    ask_order: int = 100
    question: str = ""
    stages: tuple[str, ...] = ()


def _booking_schema(resource_label: str = "resource", service_label: str = "service") -> tuple[SlotSpec, ...]:
    return (
        SlotSpec("resource", "string", True, 1, f"Which {resource_label}?", ("find", "choose_time", "confirm")),
        SlotSpec("service", "string", False, 2, f"Which {service_label}?", ("find", "confirm")),
        SlotSpec("date", "string", True, 3, "Which date?", ("choose_time", "confirm")),
        SlotSpec("time", "string", True, 4, "Which time?", ("choose_time", "confirm")),
        SlotSpec("selected_slot", "int", False, 5, "", ("confirm",)),
        SlotSpec("booking_ref", "int", False, 6, "", ("done",)),
    )


DEFAULT_SLOT_SCHEMAS: dict[str, tuple[SlotSpec, ...]] = {
    "hospital": _booking_schema("doctor", "department"),
    "clinic": _booking_schema("doctor", "department"),
    "dental": _booking_schema("dentist", "treatment"),
    "diagnostic_lab": _booking_schema("test center", "lab test"),
    "salon": _booking_schema("stylist", "service"),
    "service_desk": _booking_schema("specialist", "service"),
    "real_estate": (
        SlotSpec("locality", "string", True, 1, "Which area?", ("find", "search")),
        SlotSpec("property_type", "string", True, 2, "Apartment, villa, or plot?", ("find", "search")),
        SlotSpec("budget_min", "number", False, 3, "Minimum budget?", ("find", "search")),
        SlotSpec("budget_max", "number", True, 4, "Maximum budget?", ("find", "search")),
        SlotSpec("bedrooms", "int", False, 5, "How many bedrooms?", ("find", "search")),
        SlotSpec("shortlist", "list", False, 6, "", ("choose_time", "confirm")),
        SlotSpec("visit_time", "string", True, 7, "When can you visit?", ("choose_time", "confirm")),
    ),
    "customer_support": (
        SlotSpec("issue", "string", True, 1, "What issue are you facing?", ("understand", "look_up", "act")),
        SlotSpec("order_ref", "string", False, 2, "What is your order reference?", ("look_up", "act")),
        SlotSpec("urgency", "string", False, 3, "How urgent is this?", ("understand", "act")),
        SlotSpec("ticket_id", "int", False, 4, "", ("act", "close")),
        SlotSpec("resolution", "string", False, 5, "", ("close",)),
    ),
}


def get_slot_schema(business_type: str) -> tuple[SlotSpec, ...]:
    key = (business_type or "hospital").strip().lower()
    return DEFAULT_SLOT_SCHEMAS.get(key, DEFAULT_SLOT_SCHEMAS["service_desk"])


def validate_slot_values(business_type: str, values: dict[str, Any]) -> dict[str, Any]:
    """Validate domain slot values against the template schema.

    Raises ValueError on unknown slot names or wrong value types.
    """
    if not isinstance(values, dict):
        raise ValueError("slots must be a dict")
    by_name = {s.name: s for s in get_slot_schema(business_type)}
    cleaned: dict[str, Any] = {}
    for key, val in values.items():
        if key not in by_name:
            raise ValueError(f"Unknown slot '{key}' for business_type '{business_type}'.")
        if val is None or val == "":
            continue
        spec = by_name[key]
        allowed = _TYPE_CHECKERS.get(spec.slot_type, (str,))
        # Avoid Python bool passing as int.
        if spec.slot_type in ("int", "number") and isinstance(val, bool):
            raise ValueError(f"Slot '{key}' expects {spec.slot_type}, got bool.")
        if not isinstance(val, allowed):
            raise ValueError(f"Slot '{key}' expects {spec.slot_type}, got {type(val).__name__}.")
        cleaned[key] = val
    return cleaned


def to_neutral_core(legacy_state: dict[str, Any] | None) -> dict[str, Any]:
    """Project HospitalState/CallState dict into neutral core fields."""
    src = legacy_state or {}
    return {
        neutral: src.get(legacy)
        for legacy, neutral in LEGACY_TO_NEUTRAL.items()
        if src.get(legacy) not in (None, "", 0, "-")
    }


def missing_required_slots(business_type: str, filled: dict[str, Any], stage: str = "") -> list[SlotSpec]:
    """Return missing required slots in ask_order (deterministic code, not LLM output)."""
    schema = sorted(get_slot_schema(business_type), key=lambda s: s.ask_order)
    missing: list[SlotSpec] = []
    for spec in schema:
        if not spec.required:
            continue
        if stage and spec.stages and stage not in spec.stages:
            continue
        if filled.get(spec.name) in (None, "", [], 0):
            missing.append(spec)
    return missing


def next_question(business_type: str, filled: dict[str, Any], stage: str = "") -> str:
    """Return the prompt question for the next missing required slot, or ''."""
    missing = missing_required_slots(business_type, filled, stage)
    return missing[0].question if missing else ""


_COMPACT_CORE_KEYS = (
    ("contact_name", "c"),
    ("phone", "p"),
    ("intent", "i"),
    ("last_action", "ok"),
)


def render_compact_state(
    business_type: str,
    call_state: dict[str, Any] | None,
    stage: str = "",
) -> str:
    """Compact key=value state representation for non-hospital prompts (>=30% fewer tokens).

    Only includes filled core/domain slots relevant to the current stage and the next missing required slot.
    """
    src = call_state or {}
    core = to_neutral_core(src)
    parts: list[str] = []
    for key, short in _COMPACT_CORE_KEYS:
        val = core.get(key)
        if val not in (None, "", 0, "-"):
            parts.append(f"{short}:{val}")

    raw_slots = src.get("slots") or src.get("extra") or {}
    by_name = {s.name: s for s in get_slot_schema(business_type)}
    if isinstance(raw_slots, dict):
        for k, v in raw_slots.items():
            if v in (None, "", [], 0):
                continue
            spec = by_name.get(k)
            if spec and stage and spec.stages and stage not in spec.stages:
                continue
            parts.append(f"{k}:{v}")

    missing = missing_required_slots(business_type, raw_slots if isinstance(raw_slots, dict) else {}, stage)
    if missing:
        parts.append("need:" + ",".join(s.name for s in missing))
    if not parts:
        return "s:empty"
    return ";".join(parts)
