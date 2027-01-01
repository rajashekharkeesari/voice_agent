"""Gemini prefix cache ("explicit context caching") for the fixed part of each prompt.

Every request of a node starts with the same text: the rules, the hospital
directory and the tool descriptions (about 2,000+ tokens). Gemini can store
that start once and bill it at a tenth of the input price on every request
that uses it ($0.03 instead of $0.30 per 1M tokens for gemini-3.5-flash-lite).
Storage costs $1.00 per 1M tokens per hour, so a cache lives CACHE_TTL_SECONDS
after it was last extended, and is extended while calls keep using it.

How a request uses it:
  - name_for() returns the cache name for this node, or None.
  - The model is given cached_content=<name>. LangChain then leaves the system
    message and the tools out of the request (Gemini takes them from the cache).
  - A missing or outdated cache is created in the background; that request is
    sent normally, so no caller ever waits for the cache.

If Gemini refuses (the free tier has no context caching and answers 404; a
prompt below the model's minimum size answers 400), caching is switched off
for RETRY_AFTER_SECONDS and every request is sent normally.
"""

import asyncio
import hashlib
import json
import os
import time

from loguru import logger

CACHE_TTL_SECONDS = int(os.getenv("GEMINI_CACHE_TTL_SECONDS", "900"))  # 15 minutes
RETRY_AFTER_SECONDS = 30 * 60
# Don't hand out a cache that expires this soon: the request could arrive after it.
SAFETY_SECONDS = 60


def cache_key(model: str, system_text: str, tools) -> str:
    """Changes when anything in the cached prefix changes (prompt, directory, tools)."""
    tool_text = json.dumps(
        [(tool.name, tool.description, str(getattr(tool, "args_schema", ""))) for tool in tools],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(f"{model}\n{system_text}\n{tool_text}".encode("utf-8")).hexdigest()


def _gemini_tools(tools) -> list:
    """The tools in Gemini's format, converted the same way LangChain's bind_tools does."""
    from langchain_google_genai._function_utils import convert_to_genai_function_declarations

    converted = convert_to_genai_function_declarations(tools)
    return converted if isinstance(converted, list) else [converted]


class PromptCache:
    """One Gemini cache per node (key: the node's tool names)."""

    def __init__(self, model: str, client, ttl_seconds: int = CACHE_TTL_SECONDS):
        self.model = model
        self._client = client  # google.genai.Client
        self.ttl_seconds = ttl_seconds
        self._entries = {}  # node -> {"key", "name", "expires_at"}
        self._busy = {}  # node -> background task creating or extending its cache
        self._off_until = 0.0

    def name_for(self, node: str, system_text: str, tools) -> str | None:
        """The cache to use for this request, or None. Never waits."""
        now = time.monotonic()
        if now < self._off_until:
            return None
        key = cache_key(self.model, system_text, tools)
        entry = self._entries.get(node)
        if entry and entry["key"] == key and entry["expires_at"] - now > SAFETY_SECONDS:
            if entry["expires_at"] - now < self.ttl_seconds / 2:
                self._in_background(node, self._extend(node, entry))
            return entry["name"]
        self._in_background(node, self._create(node, key, system_text, tools))
        return None

    def _in_background(self, node: str, job):
        if node in self._busy:  # one job per node at a time
            job.close()
            return
        task = asyncio.create_task(job)
        self._busy[node] = task
        task.add_done_callback(lambda _: self._busy.pop(node, None))

    async def _create(self, node: str, key: str, system_text: str, tools):
        from google.genai import types

        try:
            cache = await asyncio.to_thread(
                self._client.caches.create,
                model=self.model,
                config=types.CreateCachedContentConfig(
                    display_name=f"voice-agent {node}"[:120],
                    system_instruction=system_text,
                    tools=_gemini_tools(tools),
                    ttl=f"{self.ttl_seconds}s",
                ),
            )
        except Exception as error:  # noqa: BLE001 - the call works without the cache
            already_off = time.monotonic() < self._off_until  # the other node failed first
            self._off_until = time.monotonic() + RETRY_AFTER_SECONDS
            if already_off:
                return
            logger.warning(
                "Gemini prefix cache not available ({}); sending full prompts. Trying again in {} minutes.",
                str(error)[:200],
                RETRY_AFTER_SECONDS // 60,
            )
            return

        old = self._entries.get(node)
        self._entries[node] = {"key": key, "name": cache.name, "expires_at": time.monotonic() + self.ttl_seconds}
        tokens = getattr(getattr(cache, "usage_metadata", None), "total_token_count", None)
        logger.info("Gemini prefix cache ready for {}: {} tokens, {}", node, tokens, cache.name)
        if old:  # the prompt or directory changed: the old cache is not needed any more
            await self._delete(old["name"])

    async def _extend(self, node: str, entry: dict):
        from google.genai import types

        try:
            await asyncio.to_thread(
                self._client.caches.update,
                name=entry["name"],
                config=types.UpdateCachedContentConfig(ttl=f"{self.ttl_seconds}s"),
            )
            entry["expires_at"] = time.monotonic() + self.ttl_seconds
        except Exception as error:  # noqa: BLE001
            logger.warning("Could not extend the prefix cache for {} ({}); making a new one.", node, error)
            self._entries.pop(node, None)

    async def _delete(self, name: str):
        try:
            await asyncio.to_thread(self._client.caches.delete, name=name)
        except Exception:  # noqa: BLE001 - it expires by itself anyway
            pass
