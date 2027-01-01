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
import urllib.error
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


def _load_twilio_config() -> dict | None:
    """Return Twilio WhatsApp credentials from live IntegrationConfig UI (or TWILIO_* env vars)."""
    try:
        from backend.services.integrations_service import get_live_integration

        wa = get_live_integration("whatsapp")
        if wa and str(wa.get("provider") or "meta").strip().lower() == "twilio":
            sid = str(wa.get("twilio_account_sid") or "").strip()
            token = str(wa.get("twilio_auth_token") or "").strip()
            sender = str(wa.get("twilio_from_number") or "").strip()
            if sid and token and sender:
                if not sender.startswith("whatsapp:"):
                    sender = f"whatsapp:{sender}"
                return {"sid": sid, "token": token, "sender": sender}
    except Exception as error:  # noqa: BLE001
        logger.debug("Could not load Twilio UI config ({}).", error)
    sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    sender = os.getenv("TWILIO_FROM_NUMBER", "").strip()
    if sid and token and sender:
        return {"sid": sid, "token": token, "sender": sender}
    return None


def _send_twilio(to_phone: str, body: str):
    cfg = _load_twilio_config()
    if not (cfg and to_phone and body):
        return
    sid, token, sender = cfg["sid"], cfg["token"], cfg["sender"]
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
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="ignore")[:300]
        logger.warning("Twilio notification failed (HTTP {}): {}", error.code, detail)
    except Exception as error:  # noqa: BLE001 - never break bookings for notifications
        logger.warning("Twilio notification failed ({}).", error)


def _format_whatsapp_digits(to_phone: str) -> str:
    """Digits only with country code for Meta WhatsApp Cloud API (e.g. 919392523393)."""
    digits = "".join(ch for ch in (to_phone or "") if ch.isdigit())
    if len(digits) == 10:
        return f"91{digits}"
    return digits


def _load_meta_whatsapp_config() -> dict | None:
    """Return enabled Meta WhatsApp Cloud API credentials from env or live IntegrationConfig cache."""
    env_phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    env_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    if env_phone_id and env_token:
        return {"phone_number_id": env_phone_id, "access_token": env_token}
    try:
        from backend.services.integrations_service import get_live_integration

        wa = get_live_integration("whatsapp")
        if wa and str(wa.get("provider") or "meta").strip().lower() == "meta":
            return wa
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


def send_custom_whatsapp(to_phone: str, body: str) -> dict:
    """Queue a short WhatsApp message via the configured provider (Twilio or Meta Cloud API)."""
    text = (body or "").strip()
    digits = _format_whatsapp_digits(to_phone)
    if not digits or len(digits) < 10:
        return {"success": False, "message": "Valid phone number is required."}
    if not text:
        return {"success": False, "message": "Message text is required."}
    meta = _load_meta_whatsapp_config()
    if meta:
        _run_bg(_send_meta_whatsapp, to_phone, text)
        return {"success": True, "provider": "meta", "queued": True}
    twilio = _load_twilio_config()
    if twilio:
        _run_bg(_send_twilio, to_phone, text)
        return {"success": True, "provider": "twilio", "queued": True}
    return {"success": False, "message": "WhatsApp is not configured yet."}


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
    if message and patient_phone:
        _run_bg(_send_twilio, patient_phone, message)
        _run_bg(_send_meta_whatsapp, patient_phone, message)


def fire_post_call_webhook(payload: dict):
    """Send post-call summary, outcome, sentiment, and cost to POST_CALL_WEBHOOK_URL if set."""
    webhook_url = os.getenv("POST_CALL_WEBHOOK_URL", "").strip()
    if webhook_url:
        _run_bg(_post_json, webhook_url, payload)
