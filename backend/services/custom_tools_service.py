"""CRUD, test runner, and LangChain StructuredTool builder for user-defined HTTP/webhook tools.

Each CustomTool belongs to an AgentProfile and lets the voice agent call any external
REST API or webhook mid-conversation (CRM leads, order lookup, calendar check, WhatsApp).
"""
import json
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import aiohttp
from langchain_core.tools import StructuredTool
from pydantic import Field, create_model

from backend.db.connection import get_session
from backend.models.agent_profile import AgentProfile
from backend.models.custom_tool import CustomTool

ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_TYPE_MAP: dict[str, type] = {
    "string": str,
    "number": float,
    "integer": int,
    "boolean": bool,
}

# Version counter incremented on every write so agent_runner refreshes its cached tool list.
_tools_version = 0


def get_custom_tools_version() -> int:
    return _tools_version


def invalidate_custom_tools_cache() -> None:
    global _tools_version
    _tools_version += 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", (raw or "").strip().lower()).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"tool_{cleaned}" if cleaned else ""
    if not _NAME_RE.match(cleaned):
        raise ValueError("Tool name must start with a letter and use only lowercase letters, numbers, and underscores (2-64 chars).")
    return cleaned


def _validate_url(raw: str) -> str:
    url = (raw or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URL must be a valid http:// or https:// endpoint.")
    host = (parsed.hostname or "").lower()
    # Block cloud metadata endpoints (SSRF protection) while still allowing local app endpoints.
    if host in {"169.254.169.254", "metadata.google.internal"}:
        raise ValueError("Cloud metadata URLs are not allowed.")
    return url


def _validate_method(raw: str) -> str:
    method = (raw or "POST").strip().upper()
    if method not in ALLOWED_METHODS:
        raise ValueError(f"HTTP method must be one of: {', '.join(sorted(ALLOWED_METHODS))}.")
    return method


def _normalize_parameters(params: list[dict] | None) -> list[dict]:
    if not params:
        return []
    result: list[dict] = []
    seen: set[str] = set()
    for item in params:
        if not isinstance(item, dict):
            continue
        raw_name = (item.get("name") or "").strip()
        if not raw_name:
            continue
        name = _normalize_name(raw_name)
        if name in seen:
            continue
        seen.add(name)
        ptype = (item.get("type") or "string").strip().lower()
        if ptype not in _TYPE_MAP:
            ptype = "string"
        result.append(
            {
                "name": name,
                "type": ptype,
                "description": (item.get("description") or "").strip(),
                "required": bool(item.get("required", True)),
            }
        )
    return result


def _normalize_headers(headers: dict | None) -> dict[str, str]:
    if not headers:
        return {}
    if not isinstance(headers, dict):
        raise ValueError("headers must be a JSON object of string key/value pairs.")
    return {str(k).strip(): str(v) for k, v in headers.items() if str(k).strip()}


def _safe_json_loads(raw: str, fallback: Any) -> Any:
    try:
        data = json.loads(raw or "")
        return data if isinstance(data, type(fallback)) else fallback
    except Exception:  # noqa: BLE001
        return fallback


def _tool_dict(row: CustomTool) -> dict:
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "name": row.name,
        "description": row.description,
        "method": row.method or "POST",
        "url": row.url,
        "headers": _safe_json_loads(row.headers_json, {}),
        "parameters": _safe_json_loads(row.parameters_json, []),
        "timeout_seconds": int(row.timeout_seconds or 10),
        "enabled": bool(row.enabled),
        "created_at": row.created_at,
    }


def list_custom_tools(agent_id: int, *, enabled_only: bool = False) -> list[dict]:
    with get_session() as db:
        q = db.query(CustomTool).filter(CustomTool.agent_id == agent_id)
        if enabled_only:
            q = q.filter(CustomTool.enabled.is_(True))
        rows = q.order_by(CustomTool.id.desc()).all()
        return [_tool_dict(r) for r in rows]


def get_custom_tool(tool_id: int) -> dict | None:
    with get_session() as db:
        row = db.get(CustomTool, tool_id)
        return _tool_dict(row) if row is not None else None


def create_custom_tool(
    agent_id: int,
    *,
    name: str,
    description: str,
    url: str,
    method: str = "POST",
    headers: dict | None = None,
    parameters: list[dict] | None = None,
    timeout_seconds: int = 10,
    enabled: bool = True,
) -> dict:
    clean_name = _normalize_name(name)
    clean_desc = (description or "").strip()
    if not clean_desc:
        raise ValueError("description is required so the agent knows when to call this tool.")
    clean_url = _validate_url(url)
    clean_method = _validate_method(method)
    clean_headers = _normalize_headers(headers)
    clean_params = _normalize_parameters(parameters)
    clean_timeout = max(2, min(30, int(timeout_seconds or 10)))

    with get_session() as db:
        if db.get(AgentProfile, agent_id) is None:
            raise LookupError("Agent profile not found")
        existing = (
            db.query(CustomTool)
            .filter(CustomTool.agent_id == agent_id, CustomTool.name == clean_name)
            .first()
        )
        if existing is not None:
            raise ValueError(f"A tool named '{clean_name}' already exists for this agent.")

        row = CustomTool(
            agent_id=agent_id,
            name=clean_name,
            description=clean_desc,
            method=clean_method,
            url=clean_url,
            headers_json=json.dumps(clean_headers),
            parameters_json=json.dumps(clean_params),
            timeout_seconds=clean_timeout,
            enabled=bool(enabled),
            created_at=_now(),
        )
        db.add(row)
        db.commit()
        data = _tool_dict(row)

    invalidate_custom_tools_cache()
    return data


def update_custom_tool(
    tool_id: int,
    *,
    name: str | None = None,
    description: str | None = None,
    url: str | None = None,
    method: str | None = None,
    headers: dict | None = None,
    parameters: list[dict] | None = None,
    timeout_seconds: int | None = None,
    enabled: bool | None = None,
) -> dict | None:
    with get_session() as db:
        row = db.get(CustomTool, tool_id)
        if row is None:
            return None
        if name is not None:
            row.name = _normalize_name(name)
        if description is not None:
            clean_desc = description.strip()
            if not clean_desc:
                raise ValueError("description cannot be empty.")
            row.description = clean_desc
        if url is not None:
            row.url = _validate_url(url)
        if method is not None:
            row.method = _validate_method(method)
        if headers is not None:
            row.headers_json = json.dumps(_normalize_headers(headers))
        if parameters is not None:
            row.parameters_json = json.dumps(_normalize_parameters(parameters))
        if timeout_seconds is not None:
            row.timeout_seconds = max(2, min(30, int(timeout_seconds)))
        if enabled is not None:
            row.enabled = bool(enabled)
        db.commit()
        data = _tool_dict(row)

    invalidate_custom_tools_cache()
    return data


def delete_custom_tool(tool_id: int) -> bool:
    with get_session() as db:
        row = db.get(CustomTool, tool_id)
        if row is None:
            return False
        db.delete(row)
        db.commit()
    invalidate_custom_tools_cache()
    return True


# Shared keep-alive aiohttp session (removes ~50-200 ms cold TLS handshake per custom tool call).
_http_session: aiohttp.ClientSession | None = None


def _get_http_session() -> aiohttp.ClientSession:
    global _http_session
    if _http_session is None or _http_session.closed:
        connector = aiohttp.TCPConnector(limit=20, ttl_dns_cache=300, keepalive_timeout=60)
        _http_session = aiohttp.ClientSession(connector=connector)
    return _http_session


async def execute_custom_tool(tool_spec: dict, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Invoke a CustomTool's HTTP endpoint and return a JSON-serializable result dict."""
    args = arguments or {}
    method = (tool_spec.get("method") or "POST").upper()
    url = tool_spec["url"]
    headers = dict(tool_spec.get("headers") or {})
    timeout_s = max(2, min(30, int(tool_spec.get("timeout_seconds") or 10)))

    request_kwargs: dict[str, Any] = {"headers": headers, "timeout": aiohttp.ClientTimeout(total=timeout_s)}
    if method in {"GET", "DELETE"}:
        # Query params must be strings/numbers
        request_kwargs["params"] = {
            k: ("true" if v is True else "false" if v is False else str(v))
            for k, v in args.items()
            if v is not None
        }
    else:
        request_kwargs["json"] = args

    started = time.perf_counter()
    try:
        session = _get_http_session()
        async with session.request(method, url, **request_kwargs) as resp:
            ms = round((time.perf_counter() - started) * 1000)
            raw_text = await resp.text()
            try:
                body: Any = json.loads(raw_text)
            except Exception:  # noqa: BLE001
                body = raw_text[:2000]
            ok = 200 <= resp.status < 300
            return {
                "success": ok,
                "status_code": resp.status,
                "latency_ms": ms,
                "response": body,
            }
    except Exception as error:  # noqa: BLE001
        ms = round((time.perf_counter() - started) * 1000)
        return {
            "success": False,
            "latency_ms": ms,
            "error": str(error),
        }


def _build_args_schema(tool_name: str, parameters: list[dict]):
    fields: dict[str, Any] = {}
    for param in parameters:
        pname = param.get("name")
        if not pname:
            continue
        py_type = _TYPE_MAP.get(param.get("type", "string"), str)
        desc = param.get("description") or ""
        if param.get("required", True):
            fields[pname] = (py_type, Field(..., description=desc))
        else:
            fields[pname] = (py_type | None, Field(default=None, description=desc))
    if not fields:
        return None
    return create_model(f"{tool_name}_Args", **fields)


def build_langchain_custom_tools(agent_id: int | None) -> list[StructuredTool]:
    """Convert all enabled CustomTools for an agent into LangChain StructuredTools."""
    if not agent_id:
        return []
    specs = list_custom_tools(agent_id, enabled_only=True)
    tools: list[StructuredTool] = []
    for spec in specs:
        def _make_coro(current_spec: dict):
            async def _invoke(**kwargs) -> str:
                result = await execute_custom_tool(current_spec, kwargs)
                return json.dumps(result, ensure_ascii=False)
            return _invoke

        args_schema = _build_args_schema(spec["name"], spec.get("parameters") or [])
        tools.append(
            StructuredTool.from_function(
                coroutine=_make_coro(spec),
                name=spec["name"],
                description=spec["description"],
                args_schema=args_schema,
            )
        )
    return tools
