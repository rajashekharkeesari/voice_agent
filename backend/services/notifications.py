"""Non-blocking WhatsApp/SMS confirmation and post-call webhook hooks.

All outbound calls run on background daemon threads so they add 0 ms to voice
latency and never fail a booking or hangup.

Supported env vars (all optional):
  - NOTIFY_WEBHOOK_URL: JSON POST on book/reschedule/cancel (Zapier, Make, Interakt, Gupshup, etc.)
  - POST_CALL_WEBHOOK_URL: JSON POST when a call ends (summary, outcome, sentiment, cost)
  - TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER: direct SMS/WhatsApp confirmation
    (prefix TWILIO_FROM_NUMBER with "whatsapp:" to send WhatsApp instead of SMS)
"""
import json
import os
import threading
import urllib.parse
import urllib.request
from base64 import b64encode

from loguru import logger


def _post_json(url: str, payload: dict):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            logger.info("Webhook {} -> HTTP {}", url, resp.status)
    except Exception as error:  # noqa: BLE001 - never break calls for webhooks
        logger.warning("Webhook {} failed ({}).", url, error)


def _send_twilio(to_phone: str, body: str):
    sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    sender = os.getenv("TWILIO_FROM_NUMBER", "").strip()
    if not (sid and token and sender and to_phone):
        return
    digits = "".join(ch for ch in to_phone if ch.isdigit())
    if len(digits) == 10:
        to_number = f"+91{digits}"
    elif digits:
        to_number = f"+{digits}"
    else:
        return
    if sender.startswith("whatsapp:") and not to_number.startswith("whatsapp:"):
        to_number = f"whatsapp:{to_number}"

    form = urllib.parse.urlencode({"From": sender, "To": to_number, "Body": body}).encode("utf-8")
    auth = b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        data=form,
        headers={
            "Authorization": f"Basic {auth}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            logger.info("Twilio notification sent -> HTTP {}", resp.status)
    except Exception as error:  # noqa: BLE001 - never break bookings for notifications
        logger.warning("Twilio notification failed ({}).", error)


def _run_bg(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def notify_appointment_event(
    event: str,
    *,
    appointment_id: int | None = None,
    patient_id: int | None = None,
    doctor_id: int | None = None,
    appointment_date: str = "",
    patient_phone: str = "",
    message: str = "",
):
    """Fire webhook / Twilio SMS/WhatsApp confirmation for book, reschedule, or cancel."""
    webhook_url = os.getenv("NOTIFY_WEBHOOK_URL", "").strip()
    payload = {
        "event": event,
        "appointment_id": appointment_id,
        "patient_id": patient_id,
        "doctor_id": doctor_id,
        "appointment_date": appointment_date,
        "patient_phone": patient_phone,
        "message": message,
    }
    if webhook_url:
        _run_bg(_post_json, webhook_url, payload)
    if message and patient_phone and os.getenv("TWILIO_ACCOUNT_SID", "").strip():
        _run_bg(_send_twilio, patient_phone, message)


def fire_post_call_webhook(payload: dict):
    """Send post-call summary, outcome, sentiment, and cost to POST_CALL_WEBHOOK_URL if set."""
    webhook_url = os.getenv("POST_CALL_WEBHOOK_URL", "").strip()
    if webhook_url:
        _run_bg(_post_json, webhook_url, payload)
