"""Single source of truth for tool capabilities, risk classes, and hidden tenant arguments.

Used by:
- Step 1: capability-based route pruning (replaces hospital-only ROUTE_TOOLS names).
- Step 2: confirmation/ownership/claim-holding/retry rules (risk_class: read | write | sensitive)
  and stripping owner_id/agent_id/thread_id from schemas exposed to the LLM.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import create_model

# Arguments injected server-side that must NEVER appear in the LLM-visible schema.
HIDDEN_TENANT_ARGS = frozenset({"owner_id", "agent_id", "thread_id"})

# Valid capabilities across all business templates.
VALID_CAPABILITIES = frozenset({
    "identify",
    "register",
    "search",
    "availability",
    "book",
    "change",
    "cancel",
    "lookup",
    "callback",
    "escalate",
    "info",
    "notify",
})

# Default capability for every built-in tool (hospital + generic).
TOOL_CAPABILITIES: dict[str, str] = {
    # Hospital legacy tools
    "identify_patient": "identify",
    "find_patient_by_phone": "identify",
    "find_patient_by_name": "identify",
    "register_patient": "register",
    "list_available_doctors": "search",
    "find_doctor_by_name": "search",
    "get_doctors_by_department": "search",
    "list_departments": "info",
    "list_available_slots": "availability",
    "book_appointment": "book",
    "reschedule_appointment": "change",
    "cancel_appointment": "cancel",
    "cancel_all_appointments": "cancel",
    "get_upcoming_appointments": "lookup",
    "get_hospital_info": "info",
    "request_callback": "callback",
    "escalate_to_human": "escalate",
    "send_whatsapp_appointment_update": "notify",
    # Generic multi-tenant DB tools
    "identify_contact": "identify",
    "register_contact": "register",
    "update_contact": "register",
    "list_categories": "info",
    "list_resources": "search",
    "find_resource": "search",
    "list_services": "info",
    "search_catalog": "search",
    "list_generic_slots": "availability",
    "create_booking": "book",
    "reschedule_booking": "change",
    "cancel_booking": "cancel",
    "cancel_all_bookings": "cancel",
    "get_contact_bookings": "lookup",
    "get_booking_details": "lookup",
    "get_business_info": "info",
    "check_open_now": "info",
    "create_callback": "callback",
    "join_waitlist": "callback",
    "send_whatsapp_message": "notify",
}

# Risk classes: read | write | sensitive.
# Write and sensitive tools are NEVER automatically retried or hedged.
VALID_RISK_CLASSES = frozenset({"read", "write", "sensitive"})

TOOL_RISK_CLASS: dict[str, str] = {
    # Read-only lookups (safe to cache/retry)
    "identify_patient": "read",
    "find_patient_by_phone": "read",
    "find_patient_by_name": "read",
    "identify_contact": "read",
    "list_available_doctors": "read",
    "find_doctor_by_name": "read",
    "get_doctors_by_department": "read",
    "list_departments": "read",
    "list_available_slots": "read",
    "get_upcoming_appointments": "read",
    "get_hospital_info": "read",
    "list_categories": "read",
    "list_resources": "read",
    "find_resource": "read",
    "list_services": "read",
    "search_catalog": "read",
    "list_generic_slots": "read",
    "get_contact_bookings": "read",
    "get_booking_details": "read",
    "get_business_info": "read",
    "check_open_now": "read",
    # Write actions (require care; never auto-retried or hedged)
    "register_patient": "write",
    "register_contact": "write",
    "update_contact": "write",
    "request_callback": "write",
    "create_callback": "write",
    "join_waitlist": "write",
    "escalate_to_human": "write",
    "send_whatsapp_appointment_update": "write",
    "send_whatsapp_message": "write",
    # Sensitive actions (mutating bookings: require confirmation, ownership check, claim holding)
    "book_appointment": "sensitive",
    "reschedule_appointment": "sensitive",
    "cancel_appointment": "sensitive",
    "cancel_all_appointments": "sensitive",
    "create_booking": "sensitive",
    "reschedule_booking": "sensitive",
    "cancel_booking": "sensitive",
    "cancel_all_bookings": "sensitive",
}

# Route -> allowed capabilities (works identically for every business template).
ROUTE_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "faq": ("info",),
    "social": (),
    "identify": ("identify", "register"),
    "slots": ("availability", "search"),
    "book": ("book", "availability"),
    "reschedule": ("change", "availability", "lookup"),
    "cancel": ("cancel", "lookup"),
    "callback": ("callback",),
    "escalate": ("escalate", "callback"),
    "search": ("search", "info"),
}


def get_tool_capability(tool_name: str, overrides: dict[str, str] | None = None) -> str:
    if overrides and tool_name in overrides:
        cap = str(overrides[tool_name]).strip().lower()
        if cap in VALID_CAPABILITIES:
            return cap
    return TOOL_CAPABILITIES.get(tool_name, "")


def get_tool_risk_class(tool_name: str, custom_risk: str | None = None) -> str:
    """Return 'read' | 'write' | 'sensitive'. Unknown/custom tools default to 'write' (safe)."""
    if custom_risk:
        norm = str(custom_risk).strip().lower()
        if norm in VALID_RISK_CLASSES:
            return norm
    return TOOL_RISK_CLASS.get(tool_name, "write")


def is_sensitive_tool(tool_name: str, custom_risk: str | None = None) -> bool:
    return get_tool_risk_class(tool_name, custom_risk) == "sensitive"


def is_mutating_tool(tool_name: str, custom_risk: str | None = None) -> bool:
    return get_tool_risk_class(tool_name, custom_risk) in ("write", "sensitive")


def phone_tools() -> tuple[str, ...]:
    return (
        "identify_patient",
        "find_patient_by_phone",
        "register_patient",
        "identify_contact",
        "register_contact",
    )


def action_tools() -> tuple[str, ...]:
    return tuple(name for name, risk in TOOL_RISK_CLASS.items() if risk == "sensitive")


def strip_tenant_args_schema(tool: Any):
    """Return a copy of tool's Pydantic args_schema with owner_id/agent_id/thread_id removed."""
    schema = getattr(tool, "args_schema", None)
    if schema is None or not hasattr(schema, "model_fields"):
        return schema
    fields = schema.model_fields
    if not any(arg in fields for arg in HIDDEN_TENANT_ARGS):
        return schema
    kept: dict[str, Any] = {}
    for fname, finfo in fields.items():
        if fname in HIDDEN_TENANT_ARGS:
            continue
        annotation = finfo.annotation if finfo.annotation is not None else Any
        kept[fname] = (annotation, finfo)
    return create_model(f"{getattr(tool, 'name', 'tool')}_PublicArgs", **kept)


def hide_tenant_args_from_tool(tool: StructuredTool) -> StructuredTool:
    """Return a StructuredTool whose LLM-visible schema excludes owner_id/agent_id/thread_id."""
    public_schema = strip_tenant_args_schema(tool)
    if public_schema is getattr(tool, "args_schema", None):
        return tool
    return StructuredTool(
        name=tool.name,
        description=tool.description,
        args_schema=public_schema,
        func=tool.func,
        coroutine=tool.coroutine,
        metadata=dict(getattr(tool, "metadata", None) or {}),
    )
