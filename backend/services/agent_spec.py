"""AgentSpec compiler, cache, and per-call pack-version pinning (Step 2).

Compiles (DomainPack + AgentProfile + overrides) ONCE per
(agent_id, pack_version, config_version) so live calls only add retrieved
knowledge (block 5) and live state (block 6).
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from backend.services.domain_pack import DomainPack, load_pack
from backend.services.guardrails import compose_guardrail_block, get_agent_prompt_version
from backend.services.persona_service import PersonaConfig, build_style_block, get_persona


@dataclass(frozen=True)
class AgentSpec:
    agent_id: int | None
    owner_id: int | None
    pack_id: str
    pack_version: int
    config_version: int
    enabled_tools: tuple[str, ...]
    capability_map: dict[str, str]
    stages: tuple[dict[str, Any], ...]
    slots: tuple[dict[str, Any], ...]
    guardrail_block: str
    style_block: str
    persona: dict[str, Any]
    endpointing: dict[str, int]
    vocabulary: dict[str, dict[str, str]]
    static_prefix: str  # blocks 1-4 compiled once


# Cache keyed strictly by (agent_id, pack_version, config_version).
_spec_cache: dict[tuple[int | None, int, int], AgentSpec] = {}
# Active call pinned specs: thread_id -> AgentSpec (unchanged even if pack/agent updates mid-call).
_pinned_calls: dict[str, AgentSpec] = {}
# Request/turn-scoped ContextVar so prompts, tool loading, and scoping read the pinned spec directly.
current_pinned_spec: ContextVar[AgentSpec | None] = ContextVar("current_pinned_spec", default=None)


def invalidate_agent_spec(agent_id: int | None = None) -> None:
    if agent_id is None:
        _spec_cache.clear()
        return
    for key in list(_spec_cache):
        if key[0] == agent_id:
            _spec_cache.pop(key, None)


def compile_agent_spec(
    agent: dict[str, Any],
    *,
    pinned_version: int | None = None,
    config_version: int | None = None,
) -> AgentSpec:
    """Compile a DomainPack + agent config/overrides into a cached AgentSpec."""
    agent_id = agent.get("id")
    owner_id = agent.get("owner_id")
    pack_id = str(agent.get("domain_pack") or agent.get("business_type") or "service_desk").strip().lower()
    target_version = pinned_version or int(agent.get("pack_version") or 1)
    cfg_ver = config_version if config_version is not None else get_agent_prompt_version(agent_id)

    key = (agent_id, target_version, cfg_ver)
    cached = _spec_cache.get(key)
    if cached is not None and cached.pack_id == pack_id:
        return cached

    pack: DomainPack = load_pack(pack_id, target_version)
    overrides = agent.get("pack_overrides") if isinstance(agent.get("pack_overrides"), dict) else {}

    # Persona merge: pack defaults -> agent persona -> pack_overrides.persona
    persona_overrides = dict(agent.get("persona") or {})
    if isinstance(overrides.get("persona"), dict):
        persona_overrides.update(overrides["persona"])
    persona: PersonaConfig = get_persona(pack_id, persona_overrides)
    style_block = build_style_block(persona)

    # Guardrails: platform + pack domain + tenant additive restrictions
    guardrail_block = compose_guardrail_block(
        pack_id,
        forbidden_topics=overrides.get("forbidden_topics"),
        escalation_contact=str(overrides.get("escalation_contact") or ""),
        extra_instructions=str(agent.get("custom_instructions") or ""),
    )

    # Tool scoping from pack + optional secondary capability packs + tenant toggle (use_builtin_db=False strips DB tools)
    use_builtin = True if agent.get("use_builtin_db") is None else bool(agent.get("use_builtin_db"))
    disabled = set(overrides.get("disabled_tools") or [])
    merged_cap_map = dict(pack.capability_map)
    if use_builtin:
        tool_list = [t for t in pack.enabled_tools if t not in disabled]
        for sec_id in overrides.get("secondary_packs") or []:
            try:
                sec = load_pack(str(sec_id).strip().lower())
            except FileNotFoundError:
                continue
            for t in sec.enabled_tools:
                if t not in disabled and t not in tool_list:
                    tool_list.append(t)
                    merged_cap_map.setdefault(t, sec.capability_map.get(t, "info"))
        tools = tuple(tool_list)
    else:
        tools = ("escalate_to_human",) if "escalate_to_human" in pack.enabled_tools else ()

    role = pack.prompt_blocks.get("role") or f"You are {agent.get('agent_name', 'Assistant')} for {agent.get('business_name', pack.display_name)}."
    flow = pack.prompt_blocks.get("flow") or ""
    static_prefix = "\n\n".join(p for p in (guardrail_block, f"## Role\n{role}", f"## Flow\n{flow}" if flow else "", style_block) if p)

    spec = AgentSpec(
        agent_id=agent_id,
        owner_id=owner_id,
        pack_id=pack.pack_id,
        pack_version=pack.version,
        config_version=cfg_ver,
        enabled_tools=tools,
        capability_map=merged_cap_map,
        stages=pack.stages,
        slots=pack.slots,
        guardrail_block=guardrail_block,
        style_block=style_block,
        persona=persona.to_dict(),
        endpointing=dict(pack.endpointing),
        vocabulary=dict(pack.vocabulary),
        static_prefix=static_prefix,
    )
    _spec_cache[key] = spec
    return spec


def pin_call_pack(thread_id: str, agent: dict[str, Any]) -> AgentSpec:
    """Pin an AgentSpec at call start; mid-call pack/agent updates won't affect this call."""
    existing = _pinned_calls.get(thread_id)
    if existing is not None:
        return existing
    spec = compile_agent_spec(agent)
    _pinned_calls[thread_id] = spec
    return spec


def get_pinned_spec(thread_id: str) -> AgentSpec | None:
    return _pinned_calls.get(thread_id)


def release_call_pack(thread_id: str) -> None:
    _pinned_calls.pop(thread_id, None)


def release_all_call_packs() -> None:
    _pinned_calls.clear()
