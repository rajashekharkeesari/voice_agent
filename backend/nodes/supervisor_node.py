"""Supervisor node: the front desk of the call.

It decides who answers this turn. If the turn is an appointment turn it does
nothing and the graph moves on to the appointment node. Otherwise it answers
itself: greeting, identifying the patient, hospital questions, availability.

The call details (patient, reason, doctor...) are fields of the graph state. The
node reads them from `state`, and returns what changed this turn (collected by
call_details.collecting) so the next turn finds them there.
"""

from loguru import logger

from backend.states.call_state import normalize_state_keys
from backend.agents.prompts import SUPERVISOR_TOOLS, build_supervisor_prompt
from backend.nodes.agent_runner import (
    add_turn,
    load_directory,
    run_turn,
    thread_id_from_config,
)
from backend.nodes.call_details import collecting, from_state
from backend.nodes.conditional_node import choose_route

ERROR_REPLY = "Sorry, something went wrong. Please try again."


async def supervisor_node(state, config):
    # The appointment node already answered this turn and the graph came back
    # here. Do nothing, or its reply would be overwritten.
    if state.handled:
        return {}

    thread_id = thread_id_from_config(config)
    with collecting() as learned:
        route = await choose_route(thread_id, state)
        if route == "appointment":
            return {"route": route, **normalize_state_keys(learned)}

        directory = await load_directory()
        # What the state says, plus what this turn has learned already.
        prompt = build_supervisor_prompt(thread_id, {**from_state(state), **learned}, state.language, directory)
        try:
            reply = await run_turn(prompt, state, thread_id, tool_names=SUPERVISOR_TOOLS)
        except Exception as error:  # noqa: BLE001 - never leave the caller in silence
            logger.error("supervisor_node failed: {}", error)
            reply = ERROR_REPLY

        reply = reply or "Sorry, could you repeat that?"
        return {
            "route": route,
            "output": reply,
            "messages_list": add_turn(state, state.input, reply),
            **normalize_state_keys(learned),
        }
