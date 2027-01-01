"""Appointment node: runs the book / reschedule / cancel flow."""

from loguru import logger

from backend.states.call_state import normalize_state_keys
from backend.agents.prompts import APPOINTMENT_TOOLS, build_appointment_prompt
from backend.nodes.agent_runner import (
    add_turn,
    load_directory,
    run_turn,
    thread_id_from_config,
)
from backend.nodes.call_details import collecting, from_state

ERROR_REPLY = "Sorry, I could not do that. Please tell me the doctor and date again."


async def appointment_node(state, config):
    thread_id = thread_id_from_config(config)
    with collecting() as learned:
        directory = await load_directory()
        # What the state says (the supervisor's routing details are in it already),
        # plus what this turn has learned.
        prompt = build_appointment_prompt(thread_id, {**from_state(state), **learned}, state.language, directory)
        try:
            reply = await run_turn(prompt, state, thread_id, tool_names=APPOINTMENT_TOOLS)
        except Exception as error:  # noqa: BLE001 - never leave the caller in silence
            logger.error("appointment_node failed: {}", error)
            reply = ERROR_REPLY

        reply = reply or "Could you repeat the appointment details?"
        return {
            "output": reply,
            "messages_list": add_turn(state, state.input, reply),
            "handled": True,  # tells the graph this turn is finished
            **normalize_state_keys(learned),
        }
