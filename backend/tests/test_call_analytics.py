"""Post-call analytics (outcome, summary, sentiment) and notification hooks."""
from backend.services.call_analytics import analyze_session
from backend.services.notifications import fire_post_call_webhook, notify_appointment_event


def test_booked_outcome():
    turns = [
        {"kind": "greeting", "user_text": "", "tools": []},
        {"kind": "answer", "user_text": "Yes please thanks", "tools": [{"name": "book_appointment", "ok": True}]},
    ]
    result = analyze_session(turns)
    assert result["outcome"] == "booked"
    assert result["sentiment"] == "positive"
    assert "booked" in result["summary"].lower()


def test_rescheduled_and_cancelled_outcomes():
    assert analyze_session([{"kind": "answer", "user_text": "move it", "tools": [{"name": "reschedule_appointment", "ok": True}]}])["outcome"] == "rescheduled"
    assert analyze_session([{"kind": "answer", "user_text": "cancel it", "tools": [{"name": "cancel_appointment", "ok": True}]}])["outcome"] == "cancelled"


def test_callback_outcome_and_frustrated_sentiment():
    turns = [{"kind": "answer", "user_text": "I want to talk to a human", "tools": [{"name": "request_callback", "ok": True}]}]
    result = analyze_session(turns)
    assert result["outcome"] == "callback_requested"
    assert result["sentiment"] == "frustrated"


def test_urgent_sentiment():
    turns = [{"kind": "answer", "user_text": "I have severe chest pain", "tools": []}]
    result = analyze_session(turns)
    assert result["outcome"] == "inquiry"
    assert result["sentiment"] == "urgent"


def test_abandoned_outcome():
    assert analyze_session([{"kind": "greeting", "user_text": "", "tools": []}])["outcome"] == "abandoned"


def test_notifications_safe_without_env(monkeypatch):
    monkeypatch.delenv("NOTIFY_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("POST_CALL_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("TWILIO_ACCOUNT_SID", raising=False)
    notify_appointment_event("booked", appointment_id=1, patient_phone="9876543210", message="hi")
    fire_post_call_webhook({"event": "call_ended", "session_id": 1})
