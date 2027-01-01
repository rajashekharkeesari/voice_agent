import json
from datetime import datetime, timezone

from backend.models.call_state import CallState

# The details recorded about a call. The voice bot's code writes them (routing,
# nodes/auto_save.py, nodes/turn_state.py); the update_call_state MCP tool can
# still write the same names. thread_id and last_updated are handled separately.
CALL_STATE_FIELDS = (
    "patient_id",
    "patient_name",
    "patient_phone_number",
    "existing_patient",
    "reason_for_call",
    "call_type",
    "doctor_name",
    "doctor_id",
    "preferred_date",
    "preferred_time",
    "slot_id",
    "appointment_id",
    "offered",
    "upcoming_appointments",
    "booking_status",
    "language",
    "stage",
    "confirmed",
    "owner_id",
    "slots_json",
)


class CallStateService:
    """Reads and writes what we know about one call, keyed by thread_id.

    It is filled in by code while the caller talks (so the model needn't call a
    tool to write it), and it tells us which step the call is in.
    """

    def __init__(self, session):
        self.session = session

    def find(self, thread_id: str) -> dict | None:
        """Return the saved state, or None if nothing was saved yet."""
        row = self._query(thread_id)
        return self._to_dict(row) if row else None

    def get(self, thread_id: str) -> dict:
        """Return the saved state, creating an empty one on first use."""
        return self._to_dict(self._get_or_create(thread_id))

    def update(self, thread_id: str, owner_id: int | None = None, **fields) -> dict:
        """Save the given fields. Empty values ("" or None) are ignored.

        If `slots` (dict) is passed, merge it into `slots_json` safely.
        """
        row = self._get_or_create(thread_id)
        if owner_id is not None and not row.owner_id:
            row.owner_id = owner_id
        incoming_slots = fields.pop("slots", None)
        if isinstance(incoming_slots, dict) and incoming_slots:
            try:
                current = json.loads(row.slots_json or "{}")
                if not isinstance(current, dict):
                    current = {}
            except (TypeError, ValueError):
                current = {}
            current.update({k: v for k, v in incoming_slots.items() if v not in (None, "")})
            row.slots_json = json.dumps(current)
        _neutral_to_col = {
            "contact_id": "patient_id",
            "contact_name": "patient_name",
            "contact_phone_number": "patient_phone_number",
            "existing_contact": "existing_patient",
            "resource_id": "doctor_id",
            "resource_name": "doctor_name",
            "booking_id": "appointment_id",
            "upcoming_bookings": "upcoming_appointments",
        }
        for name, value in fields.items():
            col = _neutral_to_col.get(name, name)
            if col in CALL_STATE_FIELDS and value not in (None, ""):
                setattr(row, col, value)
        row.last_updated = datetime.now(timezone.utc).isoformat()
        self.session.commit()
        self.session.refresh(row)
        return self._to_dict(row)

    def _query(self, thread_id: str) -> CallState | None:
        return (
            self.session.query(CallState)
            .filter(CallState.thread_id == thread_id)
            .first()
        )

    def _get_or_create(self, thread_id: str) -> CallState:
        row = self._query(thread_id)
        if row is None:
            row = CallState(thread_id=thread_id)
            self.session.add(row)
            self.session.commit()
            self.session.refresh(row)
        return row

    @staticmethod
    def _to_dict(row: CallState) -> dict:
        data = {"thread_id": row.thread_id, "last_updated": row.last_updated}
        for name in CALL_STATE_FIELDS:
            data[name] = getattr(row, name)
        try:
            parsed = json.loads(row.slots_json or "{}")
            data["slots"] = parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            data["slots"] = {}
        return data
