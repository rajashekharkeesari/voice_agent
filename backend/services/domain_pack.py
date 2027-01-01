"""Versioned Domain Pack interface, validator, loader, registry, and diff (Step 1).

Packs live at: backend/packs/<pack_id>/v<N>/pack.json (plus optional plugin.py).
Every pack declares its slots, capabilities, stages, guardrails, persona, endpointing,
vocabulary, booking rules, and starter data on one shared runtime.
"""

from __future__ import annotations

import json
import pathlib
from dataclasses import asdict, dataclass, field
from typing import Any

from backend.services.persona_service import validate_persona
from backend.services.tool_registry import VALID_CAPABILITIES, get_tool_capability, get_tool_risk_class

PACKS_DIR = pathlib.Path(__file__).resolve().parent.parent / "packs"
ALLOWED_SLOT_TYPES = frozenset({"string", "int", "number", "bool", "list"})
ALLOWED_PACK_CAPABILITIES = VALID_CAPABILITIES | {"ticket"}
_TOOL_ALIASES = {"list_available_slots": "list_generic_slots"}


@dataclass(frozen=True)
class DomainPack:
    pack_id: str
    version: int
    display_name: str
    has_bookings: bool
    languages: tuple[str, ...]
    slots: tuple[dict[str, Any], ...]
    enabled_tools: tuple[str, ...]
    capability_map: dict[str, str]
    stages: tuple[dict[str, Any], ...]
    prompt_blocks: dict[str, str]
    guardrails: tuple[dict[str, Any], ...]
    persona: dict[str, Any]
    endpointing: dict[str, int]
    vocabulary: dict[str, dict[str, str]]
    booking_rules: dict[str, Any]
    identification_rule: str
    required_contact_fields: tuple[str, ...]
    starter_data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_pack(raw: dict[str, Any]) -> DomainPack:
    """Strictly validate a pack dictionary and return a typed DomainPack."""
    if not isinstance(raw, dict):
        raise ValueError("Pack must be a JSON object")

    pack_id = str(raw.get("pack_id") or "").strip().lower()
    if not pack_id:
        raise ValueError("pack_id is required")
    version = int(raw.get("version") or 0)
    if version < 1:
        raise ValueError(f"pack '{pack_id}' version must be >= 1")
    display_name = str(raw.get("display_name") or pack_id).strip()
    has_bookings = bool(raw.get("has_bookings", True))
    languages = tuple(str(x).strip() for x in (raw.get("languages") or ["en-IN", "hi-IN", "te-IN"]))

    # Slots validation
    slots_out: list[dict[str, Any]] = []
    seen_slots: set[str] = set()
    for item in raw.get("slots") or []:
        sname = str(item.get("name") or "").strip()
        stype = str(item.get("type") or "string").strip().lower()
        if not sname or sname in seen_slots:
            raise ValueError(f"pack '{pack_id}' has duplicate or empty slot name '{sname}'")
        if stype not in ALLOWED_SLOT_TYPES:
            raise ValueError(f"pack '{pack_id}' slot '{sname}' has invalid type '{stype}'")
        seen_slots.add(sname)
        slots_out.append({
            "name": sname,
            "type": stype,
            "required": bool(item.get("required", False)),
            "ask_order": int(item.get("ask_order", 100)),
            "stages": list(item.get("stages") or []),
            "questions": dict(item.get("questions") or {}),
        })

    # Tools & capabilities validation
    enabled_tools = tuple(str(t).strip() for t in (raw.get("enabled_tools") or []))
    cap_map = {str(k): str(v).strip().lower() for k, v in (raw.get("capability_map") or {}).items()}
    for tool_name in enabled_tools:
        canonical = _TOOL_ALIASES.get(tool_name, tool_name)
        cap = cap_map.get(tool_name) or cap_map.get(canonical) or get_tool_capability(canonical)
        if not cap or cap not in ALLOWED_PACK_CAPABILITIES:
            raise ValueError(f"pack '{pack_id}' tool '{tool_name}' has invalid/missing capability '{cap}'")
        cap_map[tool_name] = cap
        # Ensure risk class resolves cleanly
        get_tool_risk_class(canonical)

    # Stages validation
    stages_out: list[dict[str, Any]] = []
    for st in raw.get("stages") or []:
        st_name = str(st.get("name") or "").strip()
        st_caps = [str(c).strip().lower() for c in (st.get("capabilities") or [])]
        if not st_name:
            raise ValueError(f"pack '{pack_id}' has unnamed stage")
        for c in st_caps:
            if c not in ALLOWED_PACK_CAPABILITIES:
                raise ValueError(f"pack '{pack_id}' stage '{st_name}' has unknown capability '{c}'")
        stages_out.append({"name": st_name, "capabilities": st_caps})

    # Guardrails validation
    guardrails_out: list[dict[str, Any]] = []
    for idx, g in enumerate(raw.get("guardrails") or [], start=1):
        if isinstance(g, str):
            guardrails_out.append({"id": f"{pack_id}.g{idx}", "text": g.strip(), "check": ""})
        elif isinstance(g, dict):
            text = str(g.get("text") or "").strip()
            if not text:
                raise ValueError(f"pack '{pack_id}' guardrail #{idx} has empty text")
            guardrails_out.append({
                "id": str(g.get("id") or f"{pack_id}.g{idx}").strip(),
                "text": text,
                "check": str(g.get("check") or "").strip(),
            })

    # Persona validation
    persona_cfg = validate_persona(dict(raw.get("persona") or {}))

    # Endpointing validation
    endpointing = {str(k): max(150, min(3000, int(v))) for k, v in (raw.get("endpointing") or {}).items()}

    return DomainPack(
        pack_id=pack_id,
        version=version,
        display_name=display_name,
        has_bookings=has_bookings,
        languages=languages,
        slots=tuple(slots_out),
        enabled_tools=enabled_tools,
        capability_map=cap_map,
        stages=tuple(stages_out),
        prompt_blocks=dict(raw.get("prompt_blocks") or {}),
        guardrails=tuple(guardrails_out),
        persona=persona_cfg.to_dict(),
        endpointing=endpointing,
        vocabulary=dict(raw.get("vocabulary") or {}),
        booking_rules=dict(raw.get("booking_rules") or {}),
        identification_rule=str(raw.get("identification_rule") or "phone_and_name"),
        required_contact_fields=tuple(raw.get("required_contact_fields") or []),
        starter_data=dict(raw.get("starter_data") or {}),
    )


# Cache keyed strictly by (pack_id, version). Immutable once published.
_pack_cache: dict[tuple[str, int], DomainPack] = {}


def clear_pack_cache() -> None:
    _pack_cache.clear()


def list_pack_versions(pack_id: str) -> list[int]:
    pid = (pack_id or "").strip().lower()
    pdir = PACKS_DIR / pid
    if not pdir.is_dir():
        return []
    versions: list[int] = []
    for child in pdir.iterdir():
        if child.is_dir() and child.name.startswith("v") and (child / "pack.json").is_file():
            try:
                versions.append(int(child.name[1:]))
            except ValueError:
                continue
    return sorted(versions)


def list_packs() -> list[str]:
    if not PACKS_DIR.is_dir():
        return []
    return sorted(
        child.name for child in PACKS_DIR.iterdir() if child.is_dir() and list_pack_versions(child.name)
    )


def load_pack(pack_id: str, version: int | None = None) -> DomainPack:
    """Load and validate a pinned pack version (defaults to latest published version)."""
    pid = (pack_id or "service_desk").strip().lower()
    versions = list_pack_versions(pid)
    if not versions:
        raise FileNotFoundError(f"Domain pack '{pid}' not found under {PACKS_DIR}")
    target = version if version is not None else versions[-1]
    if target not in versions:
        raise FileNotFoundError(f"Domain pack '{pid}' v{target} not found (available: {versions})")
    key = (pid, int(target))
    cached = _pack_cache.get(key)
    if cached is not None:
        return cached
    path = PACKS_DIR / pid / f"v{target}" / "pack.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    pack = validate_pack(raw)
    _pack_cache[key] = pack
    return pack


def pack_diff(pack_id: str, old_version: int, new_version: int) -> dict[str, Any]:
    """Return a readable diff of persona, guardrails, slots, and tools between two pack versions."""
    a = load_pack(pack_id, old_version)
    b = load_pack(pack_id, new_version)
    old_slots = {s["name"] for s in a.slots}
    new_slots = {s["name"] for s in b.slots}
    old_rules = {g["id"]: g["text"] for g in a.guardrails}
    new_rules = {g["id"]: g["text"] for g in b.guardrails}
    persona_changes = {
        k: {"from": a.persona.get(k), "to": b.persona.get(k)}
        for k in set(a.persona) | set(b.persona)
        if a.persona.get(k) != b.persona.get(k)
    }
    return {
        "pack_id": pack_id,
        "from_version": old_version,
        "to_version": new_version,
        "slots_added": sorted(new_slots - old_slots),
        "slots_removed": sorted(old_slots - new_slots),
        "tools_added": sorted(set(b.enabled_tools) - set(a.enabled_tools)),
        "tools_removed": sorted(set(a.enabled_tools) - set(b.enabled_tools)),
        "guardrails_added": [k for k in new_rules if k not in old_rules],
        "guardrails_removed": [k for k in old_rules if k not in new_rules],
        "persona_changes": persona_changes,
    }
