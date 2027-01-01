"""Central cache reset helper so tests and ops can clear all module-level caches in one call."""

from __future__ import annotations


def clear_all_caches() -> None:
    """Clear every process-wide cache and reset per-call ContextVars safely."""
    try:
        from backend.services.domain_pack import clear_pack_cache

        clear_pack_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.services.agent_spec import invalidate_agent_spec, release_all_call_packs

        invalidate_agent_spec()
        release_all_call_packs()
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.services.guardrails import clear_prefix_cache

        clear_prefix_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.services.kb_retrieval import invalidate_kb_index

        invalidate_kb_index()
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.services.knowledge_service import invalidate_agent_cache

        invalidate_agent_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.nodes import tool_memory

        tool_memory.clear_shared_cache()
        tool_memory._answers.clear()
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.services import custom_tools_service

        custom_tools_service._tools_versions.clear()
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.nodes import agent_runner

        agent_runner._custom_tools_cache_by_agent.clear()
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.agents import directory

        if hasattr(directory, "_caches"):
            directory._caches.clear()
        if hasattr(directory, "_doctor_names_by_owner"):
            directory._doctor_names_by_owner.clear()
    except Exception:  # noqa: BLE001
        pass
