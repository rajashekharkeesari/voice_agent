"""Loads the hospital tools from the MCP server as LangChain tools."""

import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger
from pydantic import create_model

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8000/mcp")

# JSON schema type -> Python type, used to describe each tool's arguments.
JSON_TO_PYTHON_TYPE = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}

# Persistent MCP session owner task, so tool calls don't pay the 4-request
# initialize/teardown handshake on every call.
_mcp_queue: asyncio.Queue | None = None
_mcp_task: asyncio.Task | None = None


def _args_model(tool_name: str, input_schema: dict):
    """Build a pydantic model for a tool's arguments, so LangChain can validate them."""
    properties = (input_schema or {}).get("properties", {})
    required = set((input_schema or {}).get("required", []))

    fields = {}
    for arg_name, spec in properties.items():
        arg_type = JSON_TO_PYTHON_TYPE.get(spec.get("type", "string"), str)
        default = ... if arg_name in required else spec.get("default")
        fields[arg_name] = (arg_type, default)
    return create_model(f"{tool_name}_Args", **fields)


def _result_text(result):
    """The tool result as structured data if available, otherwise as text."""
    if getattr(result, "structuredContent", None):
        return result.structuredContent
    texts = [block.text for block in result.content or [] if getattr(block, "text", None)]
    return "\n".join(texts)


async def _mcp_worker(queue: asyncio.Queue):
    """Owns the MCP ClientSession in one task (satisfies anyio cancel scopes)."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    while True:
        try:
            async with streamable_http_client(MCP_SERVER_URL) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    while True:
                        op, args, future = await queue.get()
                        try:
                            if op == "list_tools":
                                res = (await session.list_tools()).tools
                            else:
                                tool_name, tool_args = args
                                res = _result_text(await session.call_tool(tool_name, tool_args or {}))
                            if not future.done():
                                future.set_result(res)
                        except Exception as error:  # noqa: BLE001
                            if not future.done():
                                future.set_exception(error)
                            # Break out to reconnect if the transport/session broke.
                            break
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001
            logger.warning("MCP session error ({}); reconnecting on next request.", error)
            while not queue.empty():
                _, _, future = queue.get_nowait()
                if not future.done():
                    future.set_exception(error)
            await asyncio.sleep(0.5)


def _ensure_worker() -> asyncio.Queue:
    global _mcp_queue, _mcp_task
    if _mcp_task is None or _mcp_task.done():
        _mcp_queue = asyncio.Queue()
        _mcp_task = asyncio.create_task(_mcp_worker(_mcp_queue))
    return _mcp_queue


async def _request(op: str, args=None):
    queue = _ensure_worker()
    future = asyncio.get_running_loop().create_future()
    await queue.put((op, args, future))
    return await future


async def get_mcp_tools() -> list:
    """Return every tool of the MCP server as a LangChain StructuredTool."""
    from langchain_core.tools import StructuredTool

    def make_tool(spec):
        async def run(**arguments):
            return await _request("call_tool", (spec.name, arguments))

        return StructuredTool.from_function(
            coroutine=run,
            name=spec.name,
            description=spec.description or spec.name,
            args_schema=_args_model(spec.name, spec.input_schema),
        )

    specs = await _request("list_tools")
    return [make_tool(spec) for spec in specs]
