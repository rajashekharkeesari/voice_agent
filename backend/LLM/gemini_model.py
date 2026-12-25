"""Gemini chat model that gives up quickly when it is slow to start answering.

Gemini's answer time varies a lot: normally 1-2 s to the first token, but some
requests take 4-10 s. On a phone call that is a long silence. When a fallback
model is configured, a request that has produced nothing after
first_token_timeout seconds is dropped, and the fallback answers it instead
(see get_agent_model in llm.py: primary.with_fallbacks([fallback])).

"Produced something" means text or a tool call. Gemini sometimes sends an
empty first chunk (only metadata) and then stalls, so an empty chunk does not
count as the start of the answer.

The limit cannot be set on the request itself: the Gemini API refuses a
deadline below 10 seconds ("Manually set deadline is too short"). So it is
applied here, on our side, to the wait for the first chunk with content. After
that the answer is never cut off.
"""

import asyncio

from langchain_google_genai import ChatGoogleGenerativeAI


def _has_output(chunk) -> bool:
    """True if this streamed chunk carries text or a tool call."""
    message = chunk.message
    return bool(message.content) or bool(getattr(message, "tool_call_chunks", None))


class GeminiWithFirstTokenLimit(ChatGoogleGenerativeAI):
    # Seconds to wait for the first chunk with text or a tool call. None = no limit.
    first_token_timeout: float | None = None

    async def _astream(self, *args, **kwargs):
        stream = super()._astream(*args, **kwargs)
        if not self.first_token_timeout:
            async for chunk in stream:
                yield chunk
            return

        chunks = stream.__aiter__()
        try:
            waiting = []  # empty chunks that came before the answer started
            deadline = asyncio.get_running_loop().time() + self.first_token_timeout
            while True:
                left = deadline - asyncio.get_running_loop().time()
                try:
                    chunk = await asyncio.wait_for(chunks.__anext__(), timeout=max(left, 0.001))
                except StopAsyncIteration:
                    break  # the answer ended without any text
                waiting.append(chunk)
                if _has_output(chunk):
                    break
            for chunk in waiting:
                yield chunk
            async for chunk in chunks:
                yield chunk
        finally:
            await chunks.aclose()  # also ends the HTTP request when the wait timed out
