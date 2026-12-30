from datetime import datetime, timezone

from backend.db.connection import get_session
from backend.models.callback_request import CallbackRequest
from backend.services.notifications import notify_appointment_event


def register_callback_tools(mcp):
    @mcp.tool()
    def request_callback(
        name: str,
        phone_number: str,
        reason: str,
        preferred_time: str = "",
    ):
        """Create a callback ticket so hospital reception staff can call the patient back.
        Use when the caller asks to speak to a human, or needs help outside appointments."""
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with get_session() as db:
            row = CallbackRequest(
                name=(name or "").strip(),
                phone_number=(phone_number or "").strip(),
                reason=(reason or "").strip(),
                preferred_time=(preferred_time or "").strip(),
                status="pending",
                created_at=created_at,
            )
            db.add(row)
            db.commit()
            callback_id = row.id

        notify_appointment_event(
            "callback_requested",
            patient_phone=phone_number,
            message=f"Callback requested by {name} ({phone_number}): {reason}",
        )
        return {
            "success": True,
            "callback_id": callback_id,
            "message": "Callback request saved. Our front desk will reach out shortly.",
        }
