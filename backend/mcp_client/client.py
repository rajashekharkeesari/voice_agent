"""Loads the hospital tools from the MCP server as LangChain tools."""

import os
from pathlib import Path

from dotenv import load_dotenv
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


async def get_mcp_tools() -> list:
    """Return every tool of the MCP server as a LangChain StructuredTool.

    Each tool call opens its own short MCP session, so the tools keep working
    outside the async context that created them.
    """
    from langchain_core.tools import StructuredTool
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def call_tool(tool_name: str, arguments: dict):
        async with streamable_http_client(MCP_SERVER_URL) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return _result_text(await session.call_tool(tool_name, arguments or {}))

    def make_tool(spec):
        async def run(**arguments):
            return await call_tool(spec.name, arguments)

        return StructuredTool.from_function(
            coroutine=run,
            name=spec.name,
            description=spec.description or spec.name,
            args_schema=_args_model(spec.name, spec.input_schema),
        )

    async with streamable_http_client(MCP_SERVER_URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            specs = (await session.list_tools()).tools

    return [make_tool(spec) for spec in specs]
