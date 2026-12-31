"""The LangGraph workflow of the voice assistant.

    START -> supervisor -> END                      (supervisor answers)
    START -> supervisor -> appointment -> supervisor -> END   (appointment turn)

The supervisor decides the route. For an appointment turn the appointment node
answers and sets handled=True. The graph then returns to the supervisor, which
sees handled=True and ends the turn.

Pipecat calls the graph through `compiled_graph` (see VoiceGraph below).
"""

import asyncio
import os
import time
from typing import Any, AsyncIterator

from langchain_core.runnables import Runnable
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from loguru import logger

from backend.nodes import filler
from backend.nodes.call_details import save_record
from backend.nodes.confirmation import is_yes
from backend.nodes.agent_runner import current_decision, is_mutating_active, token_sink
from backend.nodes.decision import classify_turn, fast_path_decision, filler_kind_for_route
from backend.nodes.appointment_node import appointment_node
from backend.nodes.conditional_node import supervisor_to_appointment_condition
from backend.nodes.supervisor_node import supervisor_node
from backend.pipecat.language_tracker import reply_language
from backend.pipecat.session_cost import current_session, current_turn
from backend.states.hospital_state import HospitalState

DEFAULT_THREAD_ID = "default"
DEFAULT_LANGUAGE = "en-IN"

graph = StateGraph(HospitalState)
graph.add_node("supervisor", supervisor_node)
graph.add_node("appointment", appointment_node)
graph.add_edge(START, "supervisor")
graph.add_conditional_edges(
    "supervisor",
    supervisor_to_appointment_condition,
    {"appointment": "appointment", END: END},
)
graph.add_edge("appointment", "supervisor")

# The checkpointer remembers each call's conversation between turns. It lives in
# memory, so it is cleared when the voice bot restarts. What the agent learned
# about the patient is also saved in the database (the call state tools).
app = graph.compile(checkpointer=InMemorySaver())


def _caller_text_before_last_reply(messages: list) -> str:
    """What the caller said just before the bot's last reply ("" if nothing)."""
    seen_reply = False
    for item in reversed(messages):
        if item["role"] == "assistant":
            seen_reply = True
        elif seen_reply:
            return item["content"]
    return ""


# Max time a new turn waits for a talked-over turn to finish (capped to prevent 17s stalls).
UNFINISHED_WAIT_SECONDS = float(os.getenv("UNFINISHED_WAIT_SECONDS", "6"))


def _log_failure(task: asyncio.Task):
    """A talked-over turn runs on its own: report its error instead of losing it."""
    if not task.cancelled() and task.exception() is not None:
        logger.error("A talked-over turn failed: {!r}", task.exception())


def _thread_id(config) -> str:
    """Pipecat passes the caller id as configurable.session_id."""
    configurable = (config or {}).get("configurable", {})
    return configurable.get("thread_id") or configurable.get("session_id") or DEFAULT_THREAD_ID


class VoiceGraph(Runnable):
    """Lets Pipecat's LangchainProcessor use the graph.

    Pipecat sends {"input": <what the caller said>} and speaks the text it gets back.
    get_language returns the language code of the caller's latest sentence, for
    example "te-IN". The AI model replies in that language.
    session (a SessionCost) counts the LLM tokens of this call, if given.
    """

    def __init__(self, get_language=lambda: DEFAULT_LANGUAGE, session=None):
        self.get_language = get_language
        self.session = session
        # async function(text) that speaks a line at once (the pipeline sets it to
        # push a TTSSpeakFrame). Streamed text waits in pipecat's sentence splitter
        # until the next character arrives, so a filler sent as text would only be
        # spoken together with the answer. Without it, the filler is yielded as text.
        self.speak = None
        # True while a reply is being made. The caller is not "silent" then: the bot is the one
        # who is slow (see idle_nudge.py).
        self.busy = False
        # Optional callback invoked when the caller says goodbye (used by pipeline to hang up
        # after the bot finishes speaking its farewell reply).
        self.on_farewell = None
        # The bot's last reply and its language: a name said after "What is your
        # name?" must not switch the language (see reply_language).
        self._language = None
        self._last_reply = ""
        self._expected_type = ""
        # A turn the caller talked over. It is not cancelled: it finishes in the background, so
        # what the caller said, the reply and what the tools learned (a booking, the patient)
        # reach the history and the call state. The next turn waits for it. Cancelling it lost
        # the caller's name once, and could lose a booking that was already in the database.
        self._unfinished: asyncio.Task | None = None

    def _language_for(self, user_text: str) -> str:
        detected = self.get_language()
        return reply_language(detected, self._language or detected, self._last_reply, user_text)

    async def ainvoke(self, input: Any, config=None, **kwargs) -> str:
        user_text = input["input"] if isinstance(input, dict) else str(input)
        language = self._language_for(user_text)
        # The agent reads this to count the tokens of this call's model requests.
        current_session.set(self.session)
        result = await app.ainvoke(
            # Reset the per-turn fields; the conversation history stays in the checkpointer.
            {
                "input": user_text,
                "language": language,
                "output": "",
                "route": "",
                "handled": False,
            },
            config={"configurable": {"thread_id": _thread_id(config)}},
        )
        self._language, self._last_reply = language, result["output"]
        from backend.pipecat.turn_end import expected_answer_type as _infer_expected_type

        self._expected_type = _infer_expected_type(self._last_reply)
        return result["output"]

    async def astream(self, input: Any, config=None, **kwargs) -> AsyncIterator[str]:
        """Yields a filler line as soon as a lookup starts, then the answer.

        Pipecat speaks each yielded piece right away, so the caller hears
        "One moment, I'm looking up your record." while the tools run.
        With a session, the response is recorded: latency, tools, tokens, cost.
        """
        user_text = input["input"] if isinstance(input, dict) else str(input)
        language = self._language_for(user_text)
        record = self.session.new_turn(user_text, language) if self.session else None
        self.busy = True
        unfinished = self._unfinished if self._unfinished and not self._unfinished.done() else None
        tid = _thread_id(config)
        # Step 3: When CANCEL_INTERRUPTED_TURNS=on, cancel obsolete LLM generation immediately
        # when no mutating tool is running so the next turn never waits behind an old reply.
        cancel_interrupted = os.getenv("CANCEL_INTERRUPTED_TURNS", "off").strip().lower() in ("on", "1", "true", "yes")
        if cancel_interrupted and unfinished is not None and not is_mutating_active(tid):
            unfinished.cancel()
            unfinished = None
            if record is not None:
                record.prev_turn_wait_ms = 0

        lines = asyncio.Queue()
        speaker, token = filler.start_turn(lambda text: lines.put_nowait(("filler", text)))
        skip_filler = filler.should_skip_filler(user_text)
        if self.on_farewell and filler.is_farewell(user_text):
            self.on_farewell()

        # Instant 0 ms / ₹0 LLM reply for empty/unrecognized STT transcripts (even after an
        # interrupted turn) and pure social turns. Uses cached PCM audio when available.
        instant = ""
        stripped = (user_text or "").strip()
        if not stripped or stripped.startswith("The user may have said something"):
            instant = filler.repeat_reply(language)
        elif unfinished is None and filler.is_farewell(user_text):
            instant = filler.instant_social_reply(user_text, language, self._last_reply)
        elif (
            unfinished is None
            and os.getenv("INSTANT_SOCIAL_REPLIES", "off").strip().lower() in ("on", "1", "true", "yes")
        ):
            instant = filler.instant_social_reply(user_text, language, self._last_reply)
        if instant:
            filler.end_turn(token)
            self._language, self._last_reply = language, instant
            self.busy = False
            if record:
                self.session.first_text_sent(record)
                record.finish(instant, "")
                self.session.finish_turn(record)
            if self.speak:
                await self.speak(instant)
            else:
                yield instant
            return
        # Compute the 0 ms fast-path decision synchronously so run_turn() immediately gets
        # tool pruning, confirmation guard, and model tiering. For ambiguous turns, run the
        # unified decision model only when DECISION_MODEL=on explicitly (avoids wasted
        # extra LLM calls that never reach run_turn()).
        early_decision = None
        fast = fast_path_decision(user_text, self._last_reply) if unfinished is None else None
        decision_box = {"value": fast}
        decision_opt_in = os.getenv("DECISION_MODEL", "off").strip().lower() in ("on", "1", "true", "yes")
        if unfinished is None and not skip_filler:
            early = await self._early_line(user_text, language, config)
            if early:
                speaker.say(early)
            elif fast is None and decision_opt_in:
                async def _run_decision():
                    try:
                        d = await asyncio.wait_for(classify_turn(user_text, self._last_reply), timeout=0.35)
                    except asyncio.TimeoutError:
                        return
                    decision_box["value"] = d
                    logger.debug(
                        "Decision ({}, {} ms): route={} confirm={} farewell={} escalate={} tier={}",
                        d.source, d.latency_ms, d.route, d.confirm, d.farewell, d.escalate, d.complexity,
                    )
                    if d.farewell and self.on_farewell:
                        self.on_farewell()
                    if d.route in ("social", "faq") or d.farewell:
                        return
                    kind = filler_kind_for_route(d.route)
                    if kind and not got_text and not speaker.said:
                        opts = [o for o in filler.LINES.get(language, filler.LINES["en-IN"]).get(kind, []) if "{doctor}" not in o]
                        if opts:
                            speaker.say(filler._pick(opts))

                early_decision = asyncio.create_task(_run_decision())
        turn_token = current_turn.set(record)
        decision_token = current_decision.set(fast)
        sink_token = token_sink.set(lambda text: lines.put_nowait(("token", text)))
        try:
            # The task copies the current context, so the tools see this turn's
            # speaker and record, and run_turn streams tokens into `lines`.
            turn = asyncio.create_task(self._after(unfinished, self.ainvoke(input, config), record))
        finally:
            filler.end_turn(token)
            current_turn.reset(turn_token)
            current_decision.reset(decision_token)
            token_sink.reset(sink_token)

        reply = ""
        streamed = False
        next_line = None
        got_text = False  # anything for the caller (a tool line or the answer) arrived

        async def say_thinking_line():
            """"One moment." when nothing has been said yet: suppress on faq/social/farewell."""
            await asyncio.sleep(filler.THINKING_SECONDS)
            d = decision_box["value"]
            if d is not None and (d.farewell or d.route in ("social", "faq") or not d.turn_complete):
                return
            if not got_text and lines.empty() and not speaker.said and not turn.done():
                lines.put_nowait(("filler", filler.thinking_line(language)))

        thinking = (
            asyncio.ensure_future(say_thinking_line())
            if filler.THINKING_SECONDS > 0 and not skip_filler
            else None
        )
        try:
            while True:
                if next_line is None:
                    next_line = asyncio.ensure_future(lines.get())
                await asyncio.wait({next_line, turn}, return_when=asyncio.FIRST_COMPLETED)
                if not next_line.done():
                    next_line.cancel()
                    break
                kind, text = next_line.result()
                next_line = None
                got_text = True
                if record:
                    self.session.first_text_sent(record)
                if kind == "filler":
                    delay_ms = int(os.getenv("FILLER_DELAY_MS", "0"))
                    if delay_ms > 0:
                        await asyncio.sleep(delay_ms / 1000.0)
                        if not lines.empty() or turn.done():
                            continue  # real answer already arrived: skip awkward filler
                    if self.speak:
                        await self.speak(text)  # spoken right away
                    else:
                        # Pipecat joins pieces without spaces, so end the line with one.
                        yield text + " "
                else:
                    streamed = True
                    yield text

            reply = await turn
            if reply and not streamed:
                if record:
                    self.session.first_text_sent(record)
                yield reply
        finally:
            self.busy = False
            if early_decision is not None and not early_decision.done():
                early_decision.cancel()
            if thinking:
                thinking.cancel()
            if not turn.done():
                # The caller talked over the bot. Nothing more is spoken from this turn, but it
                # finishes, so its words, reply and tool results are kept (see _unfinished).
                self._unfinished = turn
                turn.add_done_callback(_log_failure)
                if record:
                    record.kind = "interrupted"
            if record:
                record.finish(reply, speaker.said)
                # Saved in the background: it waits for the answer's first audio.
                self.session.finish_turn(record)

    @staticmethod
    async def _after(unfinished: asyncio.Task | None, next_turn, record=None):
        """Run next_turn once the talked-over turn has finished (at most UNFINISHED_WAIT_SECONDS)."""
        if unfinished is not None:
            wait_start = time.perf_counter()
            try:
                await asyncio.wait_for(asyncio.shield(unfinished), timeout=UNFINISHED_WAIT_SECONDS)
            except Exception as error:  # noqa: BLE001 - a slow or failed turn must not block the next one
                logger.warning("The talked-over turn did not finish cleanly ({!r}).", error)
            if record is not None:
                record.prev_turn_wait_ms = round((time.perf_counter() - wait_start) * 1000)
        return await next_turn

    async def _early_line(self, user_text: str, language: str, config) -> str:
        """The tool line to say before the model answers (filler.early_line), or ""."""
        if not is_yes(user_text):
            return ""  # only a "yes" can make the next tool certain; nothing else to read
        try:
            snapshot = await app.aget_state({"configurable": {"thread_id": _thread_id(config)}})
            messages = (snapshot.values or {}).get("messages_list") or []
        except Exception as error:  # noqa: BLE001 - a missing line must not break the turn
            logger.warning("Could not read the call history ({}).", error)
            return ""
        return filler.early_line(user_text, language, self._last_reply, _caller_text_before_last_reply(messages))

    async def remember_greeting(self, caller_id: str, text: str):
        """Put the greeting into this caller's history.

        The greeting is played from a cached file, outside the graph. Without
        this, the model would not know it already greeted and would greet again.
        """
        config = {"configurable": {"thread_id": _thread_id({"configurable": {"session_id": caller_id}})}}
        await app.aupdate_state(config, {"messages_list": [{"role": "assistant", "content": text}]})
        self._last_reply = text

        if self.session:  # show the greeting in the session's conversation (it costs nothing)
            record = self.session.new_turn("", self.get_language(), kind="greeting")
            record.finish(text)
            await self.session.save_turn(record)

    async def save_record(self, caller_id: str):
        """Write the record of the call to the database, once, when the call ends.

        During the call the record lives in the graph state (memory); only a booking,
        move or cancellation is written at once (see nodes/auto_save.py).
        """
        thread_id = _thread_id({"configurable": {"session_id": caller_id}})
        try:
            snapshot = await app.aget_state({"configurable": {"thread_id": thread_id}})
            if snapshot.values:  # a call with no turns has nothing to save
                await asyncio.to_thread(save_record, thread_id, dict(snapshot.values))
        except Exception as error:  # noqa: BLE001 - the end of a call must not fail on this
            logger.warning("Could not save the record of the call ({}).", error)

    def invoke(self, input: Any, config=None, **kwargs) -> str:
        return asyncio.run(self.ainvoke(input, config))


compiled_graph = VoiceGraph()