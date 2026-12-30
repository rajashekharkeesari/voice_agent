"""Telephony helpers for LiveKit SIP: Caller ID lookup, warm transfer, and outbound calls.

All functions degrade gracefully when SIP credentials or LiveKit packages are
not configured, so web-only deployments continue to work untouched.

Optional env vars:
  - LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET: LiveKit Cloud API access
  - LIVEKIT_SIP_TRUNK_ID: outbound SIP trunk ID (from LiveKit Cloud -> Telephony)
  - TRANSFER_PHONE_NUMBER: hospital front-desk phone number in E.164 (e.g. +919876543210)
"""
import asyncio
import os
import re

from loguru import logger

from backend.db.connection import get_session
from backend.models.patients import Patient
from backend.services.notifications import notify_appointment_event

_DIGITS_RE = re.compile(r"\d+")


def _normalize_10_digits(raw: str) -> str:
    digits = "".join(_DIGITS_RE.findall(raw or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits if len(digits) == 10 else ""


def extract_caller_phone(client) -> str:
    """Return a verified 10-digit phone number for a LiveKit SIP caller, or '' for web callers."""
    if client is None:
        return ""
    attrs = getattr(client, "attributes", None) or {}
    sip_number = attrs.get("sip.phoneNumber") or attrs.get("sip_phone_number") or ""
    if sip_number:
        return _normalize_10_digits(str(sip_number))

    identity = str(getattr(client, "identity", "") or getattr(client, "id", "") or "")
    if identity.startswith("sip_") or identity.startswith("sip:"):
        return _normalize_10_digits(identity)
    return ""


def lookup_returning_caller(phone_number: str) -> dict | None:
    """Look up an existing patient by verified 10-digit Caller ID."""
    clean = _normalize_10_digits(phone_number)
    if not clean:
        return None
    with get_session() as db:
        patient = db.query(Patient).filter(Patient.phone_number.like(f"%{clean}")).first()
        if patient is None:
            return None
        return {
            "patient_id": patient.id,
            "patient_name": patient.name,
            "patient_phone_number": clean,
            "existing_patient": True,
        }


async def transfer_sip_call(room_name: str, participant_identity: str, target_number: str = "") -> dict:
    """Warm-transfer an active LiveKit SIP caller to the hospital front desk."""
    target = (target_number or os.getenv("TRANSFER_PHONE_NUMBER", "")).strip()
    url = os.getenv("LIVEKIT_URL", "").strip()
    api_key = os.getenv("LIVEKIT_API_KEY", "").strip()
    api_secret = os.getenv("LIVEKIT_API_SECRET", "").strip()
    if not target:
        return {"ok": False, "message": "TRANSFER_PHONE_NUMBER is not configured."}
    if not (url and api_key and api_secret):
        return {"ok": False, "message": "LiveKit credentials are not configured."}

    tel_uri = target if target.startswith("tel:") else f"tel:{target}"
    try:
        from livekit import api as lk_api

        lk = lk_api.LiveKitAPI(url=url, api_key=api_key, api_secret=api_secret)
        try:
            await lk.sip.transfer_sip_participant(
                lk_api.TransferSIPParticipantRequest(
                    room_name=room_name,
                    participant_identity=participant_identity,
                    transfer_to=tel_uri,
                    play_dialtone=True,
                )
            )
        finally:
            await lk.aclose()
        logger.info("Transferred SIP participant {} in {} to {}", participant_identity, room_name, target)
        return {"ok": True, "message": f"Transferred to {target}."}
    except Exception as error:  # noqa: BLE001
        logger.warning("SIP transfer failed ({}).", error)
        return {"ok": False, "message": str(error)}


def place_outbound_reminder(
    *,
    to_phone: str,
    message: str,
    appointment_id: int | None = None,
    patient_id: int | None = None,
    doctor_id: int | None = None,
    appointment_date: str = "",
) -> dict:
    """Place an outbound SIP reminder call if configured, else fall back to SMS/WhatsApp hook."""
    trunk_id = os.getenv("LIVEKIT_SIP_TRUNK_ID", "").strip()
    url = os.getenv("LIVEKIT_URL", "").strip()
    api_key = os.getenv("LIVEKIT_API_KEY", "").strip()
    api_secret = os.getenv("LIVEKIT_API_SECRET", "").strip()

    # Always fire SMS/WhatsApp notification hook if configured.
    notify_appointment_event(
        "reminder",
        appointment_id=appointment_id,
        patient_id=patient_id,
        doctor_id=doctor_id,
        appointment_date=appointment_date,
        patient_phone=to_phone,
        message=message,
    )

    if not (trunk_id and url and api_key and api_secret):
        return {"ok": True, "channel": "notification_hook", "to": to_phone}

    digits = _normalize_10_digits(to_phone)
    dial_number = f"+91{digits}" if digits else to_phone.strip()
    room_name = f"reminder-{appointment_id or 'call'}-{digits or 'out'}"

    async def _dial():
        from livekit import api as lk_api

        lk = lk_api.LiveKitAPI(url=url, api_key=api_key, api_secret=api_secret)
        try:
            await lk.sip.create_sip_participant(
                lk_api.CreateSIPParticipantRequest(
                    sip_trunk_id=trunk_id,
                    sip_call_to=dial_number,
                    room_name=room_name,
                    participant_identity=f"sip_{digits or 'out'}",
                    participant_name="Patient Reminder",
                )
            )
        finally:
            await lk.aclose()

    try:
        asyncio.run(_dial())
        logger.info("Placed outbound SIP reminder call to {} (room {})", dial_number, room_name)
        return {"ok": True, "channel": "sip", "room_name": room_name, "to": dial_number}
    except Exception as error:  # noqa: BLE001
        logger.warning("Outbound SIP reminder failed for {} ({}).", dial_number, error)
        return {"ok": False, "channel": "sip", "error": str(error), "to": dial_number}


def get_telephony_status() -> dict:
    """Return LiveKit SIP inbound/outbound readiness without exposing secrets."""
    url = os.getenv("LIVEKIT_URL", "").strip()
    api_key = os.getenv("LIVEKIT_API_KEY", "").strip()
    api_secret = os.getenv("LIVEKIT_API_SECRET", "").strip()
    trunk_id = os.getenv("LIVEKIT_SIP_TRUNK_ID", "").strip()
    transfer_number = os.getenv("TRANSFER_PHONE_NUMBER", "").strip()
    inbound_number = os.getenv("LIVEKIT_INBOUND_NUMBER", "").strip()

    livekit_ready = bool(url and api_key and api_secret)
    masked_trunk = f"{trunk_id[:6]}…{trunk_id[-4:]}" if len(trunk_id) > 10 else trunk_id

    return {
        "livekit_configured": livekit_ready,
        "livekit_url": url,
        "sip_trunk_configured": bool(trunk_id),
        "sip_trunk_id": masked_trunk,
        "transfer_number": transfer_number,
        "inbound_number": inbound_number,
        "outbound_ready": bool(livekit_ready and trunk_id),
        "inbound_caller_id_enabled": True,
    }


def _format_dial_number(raw: str) -> str:
    cleaned = (raw or "").strip()
    if cleaned.startswith("+"):
        digits = "".join(_DIGITS_RE.findall(cleaned))
        if len(digits) < 7:
            raise ValueError("Please enter a valid E.164 phone number (e.g. +919876543210).")
        return f"+{digits}"
    digits10 = _normalize_10_digits(cleaned)
    if digits10:
        return f"+91{digits10}"
    raise ValueError("Enter a 10-digit Indian number or E.164 number (e.g. +919876543210).")


async def place_outbound_call(
    *,
    to_number: str,
    caller_name: str = "",
    purpose: str = "",
) -> dict:
    """Place an immediate outbound SIP call via LiveKit Cloud."""
    import time as _time

    dial_number = _format_dial_number(to_number)
    trunk_id = os.getenv("LIVEKIT_SIP_TRUNK_ID", "").strip()
    url = os.getenv("LIVEKIT_URL", "").strip()
    api_key = os.getenv("LIVEKIT_API_KEY", "").strip()
    api_secret = os.getenv("LIVEKIT_API_SECRET", "").strip()

    if not (url and api_key and api_secret):
        return {
            "ok": False,
            "error": "LiveKit credentials (LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET) are not configured.",
            "to": dial_number,
        }
    if not trunk_id:
        return {
            "ok": False,
            "error": "LIVEKIT_SIP_TRUNK_ID is not set in backend/.env. Add your outbound SIP trunk ID from LiveKit Cloud -> Telephony to place real phone calls.",
            "to": dial_number,
        }

    digits = "".join(_DIGITS_RE.findall(dial_number))
    room_name = f"outbound-{int(_time.time())}-{digits[-4:]}"

    try:
        from livekit import api as lk_api

        lk = lk_api.LiveKitAPI(url=url, api_key=api_key, api_secret=api_secret)
        try:
            await lk.sip.create_sip_participant(
                lk_api.CreateSIPParticipantRequest(
                    sip_trunk_id=trunk_id,
                    sip_call_to=dial_number,
                    room_name=room_name,
                    participant_identity=f"sip_{digits}",
                    participant_name=(caller_name or "Outbound Call").strip(),
                )
            )
        finally:
            await lk.aclose()
        logger.info("Placed outbound SIP call to {} (room={}, purpose={})", dial_number, room_name, purpose)
        return {
            "ok": True,
            "channel": "sip",
            "to": dial_number,
            "room_name": room_name,
            "purpose": purpose,
        }
    except Exception as error:  # noqa: BLE001
        logger.warning("Outbound SIP call failed for {} ({}).", dial_number, error)
        return {"ok": False, "channel": "sip", "to": dial_number, "error": str(error)}
