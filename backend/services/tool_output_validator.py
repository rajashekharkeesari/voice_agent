"""Lightweight fail-closed output validator for built-in MCP & custom tools (<0.1ms)."""

from __future__ import annotations

import json
from typing import Any

MAX_TOOL_OUTPUT_CHARS = 8000

# Expected collection/boolean keys for core tools when success=True
_EXPECTED_TYPES: dict[str, tuple[str, type]] = {
    "search_catalog": ("items", list),
    "list_resources": ("resources", list),
    "list_services": ("services", list),
    "list_available_slots": ("slots", list),
    "list_generic_slots": ("slots", list),
    "identify_contact": ("found", bool),
    "identify_patient": ("found", bool),
}


def validate_tool_output(tool_name: str, result: Any, *, is_mutating: bool = False) -> Any:
    """Validate and bound tool output before auto-save and returning to the LLM.

    - Caps serialized size to MAX_TOOL_OUTPUT_CHARS.
    - For mutating (write/sensitive) tools, fails closed when `success` is missing or non-bool.
    - Checks basic field types for known lookup tools.
    """
    parsed: Any = result
    if isinstance(result, str):
        stripped = result.strip()
        if len(stripped) > MAX_TOOL_OUTPUT_CHARS:
            return {"success": False, "error": "Tool output truncated (exceeded size limit).", "preview": stripped[:400]}
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except (TypeError, ValueError):
                return {"success": False, "error": "Malformed JSON tool output."} if is_mutating else stripped
        else:
            return {"success": False, "error": "Unexpected non-JSON tool output."} if is_mutating else stripped

    if isinstance(parsed, dict):
        if is_mutating:
            if "success" not in parsed or not isinstance(parsed["success"], bool):
                return {"success": False, "error": f"Tool '{tool_name}' returned invalid status payload."}

        spec = _EXPECTED_TYPES.get(tool_name)
        if spec is not None and parsed.get("success", True) is not False:
            key, expected_type = spec
            if key in parsed and not isinstance(parsed[key], expected_type):
                return {"success": False, "error": f"Tool '{tool_name}' returned invalid type for '{key}'."}

        try:
            serialized = json.dumps(parsed, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return {"success": False, "error": "Unserializable tool output."}
        if len(serialized) > MAX_TOOL_OUTPUT_CHARS:
            return {
                "success": bool(parsed.get("success", True)),
                "truncated": True,
                "message": "Response exceeded size limit; showing partial data.",
                "preview": serialized[:400],
            }
        return parsed

    if is_mutating:
        return {"success": False, "error": f"Tool '{tool_name}' returned non-object output."}
    return result
