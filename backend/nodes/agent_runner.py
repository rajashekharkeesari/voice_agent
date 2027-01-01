"""Runs one turn of the receptionist agent. Used by both graph nodes."""

import asyncio
from contextvars import ContextVar
import json
import os
import re
import time
from datetime import date
from typing import Callable

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphRecursionError
from langgraph.prebuilt import create_react_agent
from loguru import logger

from backend.agents.directory import get_directory
from backend.agents.prompts import (
    APPOINTMENT_TOOLS,
    SUPERVISOR_TOOLS,
    build_appointment_prompt,
    build_compact_prompt,
    build_supervisor_prompt,
    split_prompt,
)
from backend.llm.llm import get_agent_model, get_prompt_cache
from backend.mcp_client.client import get_mcp_tools
from backend.nodes.auto_save import as_dict, save_tool_result
from backend.nodes.lookup_reply import (
    LOOKUP_REPLY_TOOLS,
    render_generic_lookup_reply,
    render_lookup_reply,
)
from backend.nodes.confirmation import (
    ACTION_TOOLS,
    CONFIRMED_NOTE,
    NOT_DONE_NOTE,
    Confirmations,
    action_reply,
    asked_a_question,
    looks_like_done_claim,
    last_bot_text,
    not_done_reply,
)
from backend.nodes import tool_memory
from backend.nodes.call_details import from_state
from backend.nodes.filler import say_for_tool
from backend.pipecat.session_cost import llm_callbacks, record_tool

# Optional callback for streaming LLM text chunks as they are generated.
token_sink: ContextVar[Callable[[str], None] | None] = ContextVar("token_sink", default=None)
# Optional TurnDecision computed in parallel by VoiceGraph for tool pruning, tiering & confirm guard.
current_decision: ContextVar[object | None] = ContextVar("current_decision", default=None)
# Tracks whether a mutating DB tool (book/reschedule/cancel) is actively executing per thread_id.
_mutating_threads: set[str] = set()


def is_mutating_active(thread_id: str) -> bool:
    return thread_id in _mutating_threads

# How many past messages (user + assistant) the model sees on each turn.
# Structured call facts are injected in live state, and 10 (5 turns) ensures a caller's name
# given before a phone read-back + confirmation is never dropped from context.
MAX_HISTORY_MESSAGES = 10

# The live part of the prompt is sent as a message; this tells the model it is
# information from the system, not something the caller said.
CALL_DETAILS_NOTE = "[Call details from the system, not said by the caller. Don't reply to this message.]"


def thread_id_from_config(config) -> str:
    """The id of this call's conversation (set by the workflow)."""
    return config["configurable"].get("thread_id", "default")


def message_text(content) -> str:
    """Plain text of a model message. Content can be a string or a list of blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            block.get("text", "") if isinstance(block, dict) else str(block)
            for block in content
        ]
        return " ".join(part for part in parts if part).strip()
    return str(content)


def chunk_text(content) -> str:
    """Text of one streamed piece, spaces kept ("We are" + " open").

    message_text() strips spaces, which is right for a whole message but would
    glue streamed pieces together ("We areopen").
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in content)
    return str(content or "")


def last_reply(messages) -> str:
    """Text of the last assistant message that has content."""
    for message in reversed(messages):
        if isinstance(message, AIMessage) and message.content:
            return message_text(message.content)
    return ""


ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DOCTOR_ID_BRACKET = re.compile(r"\s*\(\d+\)")  # "Dr. Nair (4)"
RECORD_ID = re.compile(r"\s*(?:\b(?:slot|appointment|doctor|patient)_id|\bid)\s*:?\s*\d+\b", re.IGNORECASE)
PHONE_DIGITS = re.compile(r"\b\d{10}\b")  # read digit by digit


def spoken_date(match) -> str:
    """"2026-12-26" -> "Saturday the 26th" (a date written as numbers is read badly aloud)."""
    try:
        day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return match.group()
    suffix = "th" if 10 <= day.day % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(day.day % 10, "th")
    return f"{day:%A} the {day.day}{suffix}"


def clean_reply(text: str, tool_names) -> str:
    """Remove things that must not be spoken.

    The model sometimes writes a tool name or JSON code block into its answer.
    Text to speech must never read raw tool calls aloud.
    """
    text = re.sub(r"```[\s\S]*?```", "", text)
    for name in tool_names:
        text = re.sub(rf"/?\b{re.escape(name)}\b(\([^)]*\))?", "", text)
    text = ISO_DATE.sub(spoken_date, text)
    text = DOCTOR_ID_BRACKET.sub("", text)
    text = RECORD_ID.sub("", text)
    text = PHONE_DIGITS.sub(lambda match: " ".join(match.group()), text)
    # Leftover punctuation at the start, e.g. ". What date would you like?"
    return re.sub(r"^[\s.,:;!?\-]+", "", text).strip()


# The end of a sentence: . ! ? or the Hindi danda, followed by whitespace (or ?/! glued to next text in any script).
# Not after titles like "Dr." ("Dr. Mehta" is one sentence).
SENTENCE_END = re.compile(r"(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bMrs)(?<!\bSt)(?:\.(?=\s)|[!?।](?=\s|[^\W\d_]|[\"'(\[]))")
# Clause boundary for long first sentences so TTS starts earlier without waiting for the full stop.
CLAUSE_END = re.compile(r"[,;:](?=\s)")
CLAUSE_FLUSH_MIN_CHARS = int(os.getenv("CLAUSE_FLUSH_MIN_CHARS", "45"))


class SentenceStreamer:
    """Collects the streamed reply and passes it on one sentence at a time.

    Text to speech starts as soon as the first sentence (or a long first clause
    when CLAUSE_FLUSH_MIN_CHARS > 0) is complete. Each chunk is cleaned first
    (clean_reply), so a tool name or raw JSON is never spoken.
    """

    def __init__(self, send, tool_names, hold=None):
        self._send = send  # function(text): gives a sentence to text to speech
        self._tool_names = tool_names
        self._hold = hold  # function(sentence) -> True: do not say this sentence
        self._buffer = ""
        self.sentences = []
        self.held = False  # a sentence was not said because hold() refused it
        # A question to the caller ends the reply: nothing after it is said. A model once asked
        # "Is that correct?", answered "Yes." itself, and went on as if the caller had agreed.
        self.asked = False

    def add(self, text: str):
        self._buffer += text or ""
        while True:
            end = SENTENCE_END.search(self._buffer)
            if end is not None:
                sentence, self._buffer = self._buffer[: end.end()], self._buffer[end.end():]
                self._pass_on(sentence)
                continue
            # Flush a long first sentence on a clause break so TTS starts sooner (~100-200 ms gain).
            if (
                CLAUSE_FLUSH_MIN_CHARS > 0
                and not self.sentences
                and len(self._buffer) >= CLAUSE_FLUSH_MIN_CHARS
            ):
                clause = CLAUSE_END.search(self._buffer, CLAUSE_FLUSH_MIN_CHARS)
                if clause is not None:
                    chunk, self._buffer = self._buffer[: clause.end()], self._buffer[clause.end():]
                    self._pass_on(chunk)
                    continue
            return

    def finish(self) -> str:
        """Pass on what is left (the last sentence may have no full stop) and return the reply."""
        self._pass_on(self._buffer)
        self._buffer = ""
        return " ".join(self.sentences)

    def _pass_on(self, text: str):
        sentence = clean_reply(text, self._tool_names)
        if self.asked:
            return  # the caller has been asked something: wait for their answer
        if sentence and self._hold is not None and (self.held or self._hold(sentence)):
            # After one held sentence the rest of this reply is not trusted either
            # ("Thank you! Anything else?" after a false "booked").
            self.held = True
            return
        if sentence:
            self.sentences.append(sentence)
            # Pipecat joins the pieces as they are, so keep a space between sentences.
            self._send(sentence + " ")
            if asked_a_question(sentence):
                self.asked = True


def history_messages(state) -> list:
    """The recent conversation as LangChain messages."""
    messages = []
    for item in state.messages_list[-MAX_HISTORY_MESSAGES:]:
        if item["role"] == "user":
            messages.append(HumanMessage(content=item["content"]))
        else:
            messages.append(AIMessage(content=item["content"]))
    return messages


def add_turn(state, user_text: str, reply: str) -> list:
    """The conversation history including this turn."""
    return state.messages_list + [
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": reply},
    ]


# MCP tools do not change while the MCP server runs, so they are loaded once.
# Built-in escalate_to_human is always included for autonomous human handoff.
# Custom HTTP/webhook tools are reloaded automatically when edited in the UI.
_tools_cache: list = []
_custom_tools_cache_by_agent: dict[int | None, tuple[int, list]] = {}
_builtin_handoff_tool = None


def _get_handoff_tool():
    global _builtin_handoff_tool
    if _builtin_handoff_tool is not None:
        return _builtin_handoff_tool
    import json
    from langchain_core.tools import StructuredTool
    from pydantic import BaseModel, Field

    class _EscalateArgs(BaseModel):
        reason: str = Field(..., description="Short reason the caller needs a human staff member.")
        caller_name: str = Field(default="Caller", description="Caller's name if known.")
        phone_number: str = Field(default="", description="Caller's 10-digit phone number if known.")

    async def _escalate(reason: str, caller_name: str = "Caller", phone_number: str = "") -> str:
        from backend.db.connection import get_session
        from backend.models.callback_request import CallbackRequest

        try:
            from backend.services.tenant_context import current_call_context

            ctx = current_call_context.get()
            with get_session() as db:
                cb = CallbackRequest(
                    owner_id=ctx.owner_id if ctx else None,
                    agent_id=ctx.agent_id if ctx else None,
                    name=(caller_name or "Caller").strip() or "Caller",
                    phone_number=(phone_number or "Active Call").strip() or "Active Call",
                    reason=f"[Human handoff] {(reason or 'Requested staff assistance').strip()}",
                    status="pending",
                )
                db.add(cb)
                db.commit()
                cb_id = cb.id
            return json.dumps(
                {
                    "success": True,
                    "callback_id": cb_id,
                    "message": "Caller escalated to human front desk. Tell them a staff member will follow up shortly.",
                }
            )
        except Exception as error:  # noqa: BLE001
            return json.dumps({"success": False, "error": str(error)})

    _builtin_handoff_tool = StructuredTool.from_function(
        coroutine=_escalate,
        name="escalate_to_human",
        description=(
            "Escalate or hand off the caller directly to a human receptionist or front-desk staff member. "
            "Call immediately when the caller asks for a human, manager, or urgent complaint help."
        ),
        args_schema=_EscalateArgs,
    )
    return _builtin_handoff_tool


_HOSPITAL_BUSINESS_TYPES = frozenset({"", "hospital", "clinic"})


def _use_generic_path_for_hospital() -> bool:
    return os.getenv("USE_GENERIC_PATH_FOR_HOSPITAL", "off").strip().lower() in ("on", "1", "true", "yes")


def _is_hospital_agent(active: dict | None) -> bool:
    if _use_generic_path_for_hospital():
        return False
    if not active:
        return True
    return str(active.get("business_type") or "hospital").strip().lower() in _HOSPITAL_BUSINESS_TYPES


_TEMPLATE_TOOL_ALIASES = {"list_available_slots": "list_generic_slots"}


def _uses_builtin_db(active: dict | None) -> bool:
    """True unless the owner turned off built-in DB tools (to use only their own CRM/custom tools)."""
    if not active:
        return True
    val = active.get("use_builtin_db")
    return True if val is None else bool(val)


def _template_enabled_tool_names(business_type: str) -> set[str]:
    from backend.services.template_service import get_template

    tpl = get_template(business_type)
    raw = tpl.get("enabled_tools") or []
    return {_TEMPLATE_TOOL_ALIASES.get(name, name) for name in raw}


async def _load_tools() -> list:
    """Built-in MCP tools (when use_builtin_db is True) + escalate_to_human + custom HTTP/CRM tools."""
    global _tools_cache
    active = None
    try:
        from backend.services.knowledge_service import get_active_agent

        active = get_active_agent()
    except Exception as error:  # noqa: BLE001
        logger.debug("Could not read active agent profile ({}); defaulting to hospital mode.", error)

    use_builtin_db = _uses_builtin_db(active)
    is_hospital = _is_hospital_agent(active)

    base_tools: list = []
    if use_builtin_db:
        if not _tools_cache:
            try:
                _tools_cache = await get_mcp_tools()
            except Exception as error:  # noqa: BLE001
                logger.warning("Could not load MCP tools ({}); continuing without them.", error)

        if is_hospital:
            base_tools = list(_tools_cache)
        else:
            from backend.services.agent_spec import current_pinned_spec

            pinned = current_pinned_spec.get()
            if pinned is not None:
                enabled = {_TEMPLATE_TOOL_ALIASES.get(n, n) for n in pinned.enabled_tools}
            else:
                btype = str((active or {}).get("business_type") or "service_desk").strip().lower()
                enabled = _template_enabled_tool_names(btype)
            base_tools = [t for t in _tools_cache if getattr(t, "name", None) in enabled]

    if not use_builtin_db or (is_hospital and base_tools and all(hasattr(t, "name") for t in base_tools)) or not is_hospital:
        handoff = _get_handoff_tool()
        if handoff.name not in {t.name for t in base_tools}:
            base_tools.append(handoff)

    # Merge user-defined custom HTTP tools for the active agent (cached per agent_id).
    custom_tools: list = []
    try:
        from backend.services.custom_tools_service import (
            build_langchain_custom_tools,
            get_custom_tools_version,
        )

        agent_id = active["id"] if active else None
        version = get_custom_tools_version(agent_id)
        cached = _custom_tools_cache_by_agent.get(agent_id)
        if cached is None or cached[0] != version:
            custom_tools = build_langchain_custom_tools(agent_id)
            _custom_tools_cache_by_agent[agent_id] = (version, custom_tools)
        else:
            custom_tools = cached[1]
    except Exception as error:  # noqa: BLE001
        logger.warning("Could not load custom tools ({}); continuing with built-in tools.", error)
        return base_tools

    if not custom_tools:
        return base_tools
    builtin_names = {getattr(t, "name", None) for t in base_tools}
    merged = base_tools + [t for t in custom_tools if t.name not in builtin_names]
    return merged


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _tool_succeeded(result) -> bool:
    """False when the tool says so ({"success": false}), True otherwise.

    MCP tools usually return their answer as JSON text, so it is read first
    (before, a failed booking was shown with a green tick in the Sessions view).
    """
    return as_dict(result).get("success") is not False


# Returned instead of running a tool when the same model message asked the caller something.
WAIT_FOR_ANSWER = (
    "You asked the caller a question, so no tool was run. Stop here and wait for their answer: "
    "do not answer it yourself and do not call tools before they reply."
)


class QuestionWatch(BaseCallbackHandler):
    """Notes when a finished model message asks the caller something.

    It runs when the model's message is complete and before its tool calls run, so the tool
    wrapper can refuse them: a model (gpt-oss) asked "Which doctor would you prefer?" and in
    the same message looked up a doctor it picked itself; another asked "Is that correct?" and
    searched the number before the caller answered.
    """

    def __init__(self):
        self.asked = False

    def on_llm_end(self, response, **kwargs):
        for generations in response.generations:
            for generation in generations:
                message = getattr(generation, "message", None)
                if message is not None and asked_a_question(message_text(message.content)):
                    self.asked = True


# Added to a repeated lookup when the caller has just confirmed.
LOOKUP_AFTER_YES = (
    "You already have this. The caller has said yes: call book_appointment, reschedule_appointment or "
    "cancel_appointment now, with the ids from the record. Do not look this up again."
)


def _with_record_facts(result, saved: dict):
    """The tool result, with what the code just recorded from it.

    The prompt of this turn was made before the tool ran, so the model would only see the
    record on the next turn. It once said "no upcoming appointments" right after the lookup,
    and read the patient's name in Hindi letters although the record has it in English.
    """
    data = as_dict(result)
    if not data:
        return result
    if "upcoming_appointments" in saved:
        data = {**data, "upcoming_appointments": saved["upcoming_appointments"]}
    if saved.get("patient_name") and isinstance(data.get("patient"), dict):
        data = {**data, "patient": {**data["patient"], "name": saved["patient_name"]}}
    return data


def _with_auto_save(tool, thread_id: str, language: str, confirmations=None, question_watch=None):
    """A copy of the tool that:
    - does nothing until the caller has confirmed, for the tools that need it
      (a phone number read back, a booking, a change, a cancellation), and tells
      the model to ask first (see confirmation.py),
    - stops a retry loop if the model repeats the exact same rejected call,
    - says a short filler line first ("Let me check our doctors."), so the
      caller isn't left in silence while the lookup runs, and
    - saves its result into the call state, so the model doesn't need an extra
      update_call_state request for it.
    """
    from backend.services.tool_registry import is_mutating_tool, strip_tenant_args_schema

    raw_fields = getattr(getattr(tool, "args_schema", None), "model_fields", {}) or {}
    public_schema = strip_tenant_args_schema(tool)
    rejected_calls: set[str] = set()

    async def run(**arguments):
        if "thread_id" in arguments or "thread_id" in raw_fields:
            arguments["thread_id"] = thread_id  # always this call's state, whatever the model wrote
        # Enforce server-side tenant scope: the model can never choose or spoof owner_id/agent_id.
        from backend.services.tenant_context import current_call_context

        ctx = current_call_context.get()
        if "owner_id" in arguments or "owner_id" in raw_fields:
            arguments["owner_id"] = int(ctx.owner_id) if (ctx and ctx.owner_id) else 0
        if "agent_id" in arguments or "agent_id" in raw_fields:
            arguments["agent_id"] = int(ctx.agent_id) if (ctx and ctx.agent_id) else 0
        if question_watch is not None and question_watch.asked:
            # The model asked the caller something in this turn: their answer comes first.
            record_tool(tool.name, 0, ok=False, arguments=arguments)
            return {"success": False, "wait_for_caller": True, "message": WAIT_FOR_ANSWER}
        # Before the filler line: the bot must not say "Booking it now." and then not book.
        if confirmations is not None:
            ask_first = confirmations.check(tool.name, arguments)
            if ask_first:
                record_tool(tool.name, 0, ok=False, arguments=arguments)
                key = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
                if key in rejected_calls:
                    # Same blocked call retried in the same turn: break the loop immediately.
                    if question_watch is not None:
                        question_watch.asked = True
                else:
                    rejected_calls.add(key)
                return {"success": False, "needs_confirmation": True, "message": ask_first}
        # The same lookup again in this call: the saved answer, with no server call and no filler line.
        repeated = tool_memory.recall(thread_id, tool.name, arguments)
        if repeated is not None:
            record_tool(tool.name, 0, ok=_tool_succeeded(repeated), arguments=arguments)
            if confirmations is not None and confirmations.said_yes and confirmations.was_asked:
                # The caller just said yes: looking up the same thing again is not the next step.
                return {**as_dict(repeated), "message": LOOKUP_AFTER_YES}
            return repeated
        say_for_tool(tool.name, language, arguments)
        started = time.perf_counter()
        is_mutating = is_mutating_tool(tool.name)
        if is_mutating:
            _mutating_threads.add(thread_id)
        try:
            result = await tool.ainvoke(arguments)
        except Exception as error:  # noqa: BLE001 - e.g. the MCP server is down
            logger.error("Tool {} failed: {}", tool.name, error)
            record_tool(tool.name, _ms_since(started), ok=False, arguments=arguments)
            # Tell the model, so it can explain to the caller instead of failing the turn.
            return {"success": False, "message": "The system is not reachable right now."}
        finally:
            if is_mutating:
                _mutating_threads.discard(thread_id)
        from backend.services.tool_output_validator import validate_tool_output

        result = validate_tool_output(tool.name, result, is_mutating=is_mutating)
        record_tool(tool.name, _ms_since(started), ok=_tool_succeeded(result), arguments=arguments)
        if confirmations is not None and tool.name in ACTION_TOOLS:
            confirmations.action_executed = True  # so "your appointment is booked" may now be said
            confirmations.last_action = (tool.name, _tool_succeeded(result))
        tool_memory.remember(thread_id, tool.name, arguments, result)
        tool_memory.forget_changed(thread_id, tool.name)  # a booking etc. changes what lookups return
        saved = await asyncio.to_thread(save_tool_result, thread_id, tool.name, arguments, result) or {}
        enriched = _with_record_facts(result, saved)
        if (
            confirmations is not None
            and os.getenv("DETERMINISTIC_LOOKUP_REPLIES", "on").strip().lower() not in ("off", "0", "false", "no")
            and getattr(confirmations, "lookup_reply", None) is None
        ):
            text = None
            if tool.name in LOOKUP_REPLY_TOOLS:
                text = render_lookup_reply(tool.name, as_dict(enriched), language, arguments)
            elif tool.name in ("list_resources", "search_catalog", "identify_contact"):
                from backend.services.tenant_context import current_call_context

                ctx = current_call_context.get()
                btype = ctx.business_type if ctx else "service_desk"
                text = render_generic_lookup_reply(tool.name, as_dict(enriched), btype, language)
            if text:
                confirmations.lookup_reply = text
        return enriched

    return StructuredTool.from_function(
        coroutine=run,
        name=tool.name,
        description=tool.description,
        args_schema=public_schema,
    )


async def warm_up():
    """Load the tools and create the models before the caller's first question.

    Without this, the first answer of a call also waits for the MCP tools to
    load. No model request is sent, so it costs nothing.
    """
    tools = await _load_tools()
    get_agent_model()
    directory = await asyncio.to_thread(get_directory)

    # Start making the Gemini prefix caches now (in the background), so the
    # first answer can already use them.
    cache = get_prompt_cache()
    if cache and tools:
        for build, names in ((build_supervisor_prompt, SUPERVISOR_TOOLS), (build_appointment_prompt, APPOINTMENT_TOOLS)):
            node_tools = [tool for tool in tools if tool.name in names]
            fixed, _ = split_prompt(build("warm-up", None, "en-IN", directory))
            cache.name_for(",".join(tool.name for tool in node_tools), fixed, node_tools)

    # Optional startup TLS/HTTP keep-alive ping (LLM_WARM_PING=on) so Turn 1 skips cold handshake (~150-300 ms).
    if os.getenv("LLM_WARM_PING", "off").strip().lower() in ("on", "1", "true", "yes"):
        try:
            model = get_agent_model()
            await asyncio.wait_for(model.ainvoke([HumanMessage(content="ok")]), timeout=5.0)
            logger.info("LLM TLS keep-alive warm ping completed.")
        except Exception as error:  # noqa: BLE001 - best-effort warm-up only
            logger.debug("LLM warm ping skipped ({!r})", error)


async def load_directory() -> str:
    """The hospital directory for the prompt (cached; see agents/directory.py)."""
    return await asyncio.to_thread(get_directory)


# Front-desk (supervisor) vs booking (appointment) capability sets for strict narrowing.
_SUPERVISOR_CAPABILITIES = frozenset({"info", "search", "identify", "register", "callback", "escalate", "notify"})
_BOOKING_CAPABILITIES = frozenset({"identify", "register", "search", "availability", "book", "change", "cancel", "lookup", "callback", "escalate", "notify", "info"})


def _scope_tools_by_node_capabilities(tools: list, node_tool_names, active: dict | None, stage: str = "") -> list:
    """Narrow tools using pack.stages capabilities when available, else node capabilities."""
    if node_tool_names is None:
        return tools
    agent_id = active["id"] if active else None
    agent_custom = _custom_tools_cache_by_agent.get(agent_id, (0, []))[1]
    always_keep = {getattr(t, "name", None) for t in agent_custom} | {"escalate_to_human"}

    if _is_hospital_agent(active):
        return [t for t in tools if t.name in node_tool_names or t.name in always_keep]

    from backend.services.agent_spec import current_pinned_spec
    from backend.services.tool_registry import get_tool_capability

    pinned = current_pinned_spec.get()
    stage_caps: set[str] | None = None
    if stage and pinned is not None and pinned.stages:
        for st in pinned.stages:
            if st.get("name") == stage:
                stage_caps = set(st.get("capabilities") or [])
                break

    is_booking_node = any(n in node_tool_names for n in ("book_appointment", "reschedule_appointment", "cancel_appointment"))
    node_caps = _BOOKING_CAPABILITIES if is_booking_node else _SUPERVISOR_CAPABILITIES
    allowed_caps = (stage_caps & node_caps) if stage_caps else node_caps
    if stage_caps and not allowed_caps:
        allowed_caps = stage_caps

    cap_map = pinned.capability_map if pinned is not None else None
    scoped = [t for t in tools if get_tool_capability(t.name, cap_map) in allowed_caps or t.name in always_keep]
    if not scoped:
        logger.warning(
            "Stage '{}' (caps={}) matched 0 tools; falling back to node-scoped set.",
            stage,
            sorted(allowed_caps),
        )
        node_scoped = [t for t in tools if get_tool_capability(t.name, cap_map) in node_caps or t.name in always_keep]
        return node_scoped if node_scoped else tools
    return scoped


async def run_turn(prompt: str, state, thread_id: str = "default", tool_names=None) -> str:
    """Answer the caller's latest sentence and return the reply text.

    The model gets the MCP tools named in tool_names (all tools if None). If one
    model request fails, only that request is retried on the fallback model
    (see get_agent_model).
    """
    from backend.services.agent_spec import current_pinned_spec, pin_call_pack
    from backend.services.knowledge_service import get_active_agent

    active = None
    try:
        active = get_active_agent()
    except Exception:  # noqa: BLE001
        active = None
    spec_token = None
    if active and not _is_hospital_agent(active):
        try:
            pinned = pin_call_pack(thread_id, active)
            spec_token = current_pinned_spec.set(pinned)
        except Exception as error:  # noqa: BLE001
            logger.debug("Could not pin AgentSpec for {} ({}).", thread_id, error)
    try:
        return await _run_turn_inner(prompt, state, thread_id, tool_names, active)
    finally:
        if spec_token is not None:
            current_pinned_spec.reset(spec_token)


async def _run_turn_inner(prompt: str, state, thread_id: str, tool_names, active) -> str:
    tools = await _load_tools()
    decision = current_decision.get()
    if tool_names is not None:
        tools = _scope_tools_by_node_capabilities(tools, tool_names, active, stage=str(getattr(state, "stage", "") or ""))
    if decision is not None and not get_prompt_cache():
        from backend.nodes.decision import tools_for_route

        route = getattr(decision, "route", "other")
        if route not in ("other", ""):
            pruned = tools_for_route(route, [t.name for t in tools])
            tools = [tool for tool in tools if tool.name in pruned]
    if getattr(state, "patient_id", None) and not get_prompt_cache():
        # Without prefix caching, drop identity tools once contact/patient_id is recorded
        # to save input tokens and prevent redundant lookups.
        tools = [
            tool for tool in tools
            if tool.name not in ("identify_patient", "register_patient", "identify_contact", "register_contact")
        ]

    # The fixed part (rules, directory) is the system message: the same for every
    # call, so Gemini can cache it. The live part (language, date, call state)
    # goes in its own message after it.
    fixed, live = split_prompt(prompt)
    messages = [SystemMessage(content=fixed)]
    if live:
        messages.append(HumanMessage(content=f"{CALL_DETAILS_NOTE}\n{live}"))
    # Ensure the caller's latest utterance retrieves relevant tenant KB entries (address, brokerage, SLA, policies)
    # even when the caller node did not pass last_input inside call_state.
    if state.input and "Reference Knowledge" not in fixed and "Reference Knowledge" not in live:
        try:
            from backend.services.kb_retrieval import format_retrieved_knowledge
            from backend.services.knowledge_service import list_knowledge_entries
            from backend.services.tenant_context import current_call_context

            _ctx = current_call_context.get()
            _aid = (_ctx.agent_id if _ctx else None) or ((active or {}).get("id") if active else None)
            _oid = (_ctx.owner_id if _ctx else None) or ((active or {}).get("owner_id") if active else None)
            if _aid:
                _entries = list_knowledge_entries(int(_aid))
                _kb = format_retrieved_knowledge(_oid, int(_aid), state.input, entries=_entries)
                if _kb:
                    messages.append(HumanMessage(content=_kb))
        except Exception:  # noqa: BLE001
            pass
    from backend.services.phone_number import spoken_digits

    heard_digits = spoken_digits(state.input)
    if len(heard_digits) >= 7:
        spaced = " ".join(heard_digits)
        hint = (
            f"[System phone check: the caller said exactly {len(heard_digits)} digits ({spaced}).]"
        )
        messages.append(HumanMessage(content=hint))
    messages += history_messages(state) + [HumanMessage(content=state.input)]

    sink = token_sink.get()

    tier = getattr(decision, "complexity", "complex") if decision is not None else "complex"
    use_simple_tier = tier == "simple" and bool(os.getenv("LLM_SIMPLE_MODEL", "").strip())
    if not tools:
        compact_messages = messages
        if os.getenv("TIER1_COMPACT_PROMPT", "off").strip().lower() in ("on", "1", "true", "yes"):
            compact_system = build_compact_prompt(live, state.language)
            compact_messages = [SystemMessage(content=compact_system)] + history_messages(state) + [HumanMessage(content=state.input)]
        model = get_agent_model(tier=tier) if use_simple_tier else get_agent_model()
        if sink is None:
            response = await model.ainvoke(compact_messages, config={"callbacks": llm_callbacks()})
            return clean_reply(message_text(response.content), [])
        sentences = SentenceStreamer(sink, [])
        async for chunk in model.astream(compact_messages, config={"callbacks": llm_callbacks()}):
            sentences.add(chunk_text(chunk.content))
            if sentences.asked:
                break
        return sentences.finish()

    # The Gemini prefix cache holds the fixed part and the tools (None: not ready or not available).
    cache = get_prompt_cache()
    cache_name = cache.name_for(",".join(tool.name for tool in tools), fixed, tools) if cache else None
    model = (
        get_agent_model(cached_content=cache_name, tier=tier)
        if use_simple_tier
        else get_agent_model(cached_content=cache_name)
    )

    # What the caller just said and what the bot asked before: the tools that
    # need a "yes" check it (see confirmation.py).
    said_so_far = [item["content"] for item in state.messages_list if item["role"] == "user"] + [state.input]
    confirmations = Confirmations(
        thread_id,
        state.input,
        last_bot_text(state),
        record=from_state(state),
        caller_texts=said_so_far,
        history=state.messages_list,
        confirm_override=getattr(decision, "confirm", "none") if decision is not None else "none",
    )
    question_watch = QuestionWatch()
    agent_tools = [_with_auto_save(tool, thread_id, state.language, confirmations, question_watch) for tool in tools]
    agent = create_react_agent(model=model, tools=agent_tools)
    callbacks = [*llm_callbacks(), question_watch]
    if sink is None:
        # The callbacks count this call's tokens for the cost shown in the UI.
        result = await agent.ainvoke({"messages": messages}, config={"callbacks": callbacks})
        # The result holds our own messages first, then the new ones the agent added.
        reply = clean_reply(last_reply(result["messages"][len(messages):]), [tool.name for tool in tools])
        return not_done_reply(state.language) if confirmations.holds_claim(reply) else reply

    # Stream the answer: each finished sentence goes to text to speech at once,
    # so the caller hears the first sentence while the model writes the rest.
    async def answer(extra_note: str = "") -> SentenceStreamer:
        """One run of the agent, spoken sentence by sentence. A sentence like
        "Your appointment is booked." is not said if no booking tool ran."""
        sentences = SentenceStreamer(sink, [tool.name for tool in tools], hold=confirmations.holds_claim)
        given = messages + [HumanMessage(content=extra_note)] if extra_note else messages
        question_watch.asked = False
        try:
            async for msg, _ in agent.astream(
                {"messages": given},
                config={"callbacks": callbacks, "recursion_limit": 5},
                stream_mode="messages",
            ):
                # Only the model's text (also when the same chunk carries a tool call). Tool calls and
                # tool results are not spoken.
                if isinstance(msg, AIMessageChunk):
                    sentences.add(chunk_text(msg.content))
                    if sentences.asked:
                        break  # stop immediately once the first question is sent (prevents repetition loops)
                elif isinstance(msg, ToolMessage) and question_watch.asked:
                    break  # the caller was asked something or a rejected call looped: end the turn here
                elif (
                    isinstance(msg, ToolMessage)
                    and confirmations.action_executed
                    and confirmations.last_action[1]
                    and not any(word in (state.input or "").lower() for word in ("both", "all", " and "))
                ):
                    # Single book/reschedule/cancel succeeded: skip the 2nd LLM call (~1.5-2.0 s and
                    # ~3,500 input tokens) and speak the deterministic confirmation from action_reply().
                    break
                elif (
                    isinstance(msg, ToolMessage)
                    and getattr(confirmations, "lookup_reply", None)
                    and not any(word in (state.input or "").lower() for word in ("both", "all", " and ", "cancel", "reschedule", "move", "change", "appointments"))
                ):
                    # Lookup tool returned a clear result: skip the 2nd LLM call (~300-500 ms and
                    # ~5,000-6,000 tokens) and speak the deterministic lookup_reply directly.
                    break
        except GraphRecursionError:
            logger.warning("Agent hit recursion_limit=5 for thread={}; stopping turn cleanly.", thread_id)
        sentences.finish()
        return sentences

    sentences = await answer()
    spoken = list(sentences.sentences)
    confirming = confirmations.said_yes and confirmations.was_asked  # the turn where the action is due
    if not confirmations.action_executed and (sentences.held or (confirming and not spoken)):
        # The model talked as if a booking, move or cancellation was done without calling the
        # tool (whatever the caller's words), or said nothing after a yes. A claim without the
        # tool counts as not done: ask the model once more to call the tool or say it is not done.
        sentences = await answer(CONFIRMED_NOTE if confirming else NOT_DONE_NOTE)
        spoken += sentences.sentences

    if confirmations.action_executed:
        name, worked = confirmations.last_action
        # It went through (or failed) and the model wrote no text about it. Or it went through and
        # the model only wrote its question before the tool ("I'll cancel that as well. Is that
        # correct?"): the caller then never heard it was done, and kept confirming a cancelled
        # appointment.
        # Or it failed and the model said it was done (held back): the caller hears that it failed.
        if (
            not spoken
            or (worked and not any(looks_like_done_claim(sentence) for sentence in spoken))
            or (not worked and sentences.held)
        ):
            line = action_reply(name, worked, state.language)
            sink(line + " ")
            spoken.append(line)
    elif getattr(confirmations, "lookup_reply", None) and not spoken:
        line = confirmations.lookup_reply
        sink(line + " ")
        spoken.append(line)
    elif sentences.held or (confirming and not spoken):
        # Something was held back, or nothing was said, and still nothing was done:
        # tell the caller the truth, and ask again.
        sorry = not_done_reply(state.language)
        sink(sorry + " ")
        spoken.append(sorry)
    return " ".join(spoken)
