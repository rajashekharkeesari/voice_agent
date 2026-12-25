from backend.db.connection import get_session
from backend.services.call_state_service import CallStateService


def register_state_tools(mcp):
    # The patient, doctor and booking result are saved by the voice bot itself
    # from the tool results (backend/nodes/auto_save.py), so this tool only has
    # the fields the model decides. A short tool is cheaper: its description is
    # sent with every model request.
    @mcp.tool()
    def update_call_state(
        thread_id: str,
        call_type: str = "",
        reason_for_call: str = "",
        preferred_date: str = "",
        preferred_time: str = "",
        slot_id: int = 0,
        stage: str = "",
    ):
        """Save call details. call_type: book|reschedule|cancel|availability|other.
        stage: in_progress|done. Pass only the fields you set."""
        fields = {
            "call_type": call_type,
            "reason_for_call": reason_for_call,
            "preferred_date": preferred_date,
            "preferred_time": preferred_time,
            "slot_id": slot_id,
            "stage": stage,
        }
        # 0 means "not given" for the id fields, the same as "" for text fields.
        fields = {name: value for name, value in fields.items() if value not in (0, "")}

        with get_session() as db:
            state = CallStateService(db).update(thread_id, **fields)
            return {"success": True, "state": state}

    @mcp.tool()
    def get_call_state(thread_id: str):
        """Read back everything recorded for this call so you can confirm
        details with the patient before taking an action."""
        with get_session() as db:
            return {"success": True, "state": CallStateService(db).get(thread_id)}