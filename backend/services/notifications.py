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


def _format_whatsapp_digits(to_phone: str) -> str:
    """Digits only with country code for Meta WhatsApp Cloud API (e.g. 919392523393)."""
    digits = "".join(ch for ch in (to_phone or "") if ch.isdigit())
    if len(digits) == 10:
        return f"91{digits}"
    return digits


def _load_meta_whatsapp_config() -> dict | None:
    """Return enabled Meta WhatsApp Cloud API credentials from IntegrationConfig (or env)."""
    env_phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    env_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    if env_phone_id and env_token:
        return {"phone_number_id": env_phone_id, "access_token": env_token}
    try:
        from backend.db.connection import get_session
        from backend.models.integration_config import IntegrationConfig

        with get_session() as db:
            row = (
                db.query(IntegrationConfig)
                .filter(IntegrationConfig.channel == "whatsapp", IntegrationConfig.enabled.is_(True))
                .order_by(IntegrationConfig.id.desc())
                .first()
            )
            if not row:
                return None
            cfg = json.loads(row.config_json or "{}")
            phone_id = str(cfg.get("phone_number_id") or "").strip()
            token = str(cfg.get("access_token") or "").strip()
            if phone_id and token:
                return {"phone_number_id": phone_id, "access_token": token}
    except Exception as error:  # noqa: BLE001 - never break bookings for notifications
        logger.debug("Could not load WhatsApp integration config ({}).", error)
    return None


def _send_meta_whatsapp(to_phone: str, body: str):
    """Send a text message via Meta WhatsApp Cloud API using Integrations UI / env credentials."""
    cfg = _load_meta_whatsapp_config()
    if not cfg:
        return
    to_digits = _format_whatsapp_digits(to_phone)
    if not to_digits or not body:
        return
    version = os.getenv("WHATSAPP_GRAPH_VERSION", "v20.0").strip() or "v20.0"
    url = f"https://graph.facebook.com/{version}/{cfg['phone_number_id']}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": to_digits,
        "type": "text",
        "text": {"body": body},
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {cfg['access_token']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            logger.info("Meta WhatsApp sent -> HTTP {}", resp.status)
    except Exception as error:  # noqa: BLE001 - never break bookings for notifications
        logger.warning("Meta WhatsApp send failed ({}).", error)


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
    """Fire webhook / Twilio / Meta WhatsApp Cloud API confirmation for book, reschedule, or cancel."""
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
    if message and patient_phone:
        _run_bg(_send_meta_whatsapp, patient_phone, message)


def fire_post_call_webhook(payload: dict):
    """Send post-call summary, outcome, sentiment, and cost to POST_CALL_WEBHOOK_URL if set."""
    webhook_url = os.getenv("POST_CALL_WEBHOOK_URL", "").strip()
    if webhook_url:
        _run_bg(_post_json, webhook_url, payload)
