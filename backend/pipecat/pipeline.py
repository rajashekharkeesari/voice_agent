"""The voice bot: microphone -> speech to text -> LangGraph -> text to speech.

Run from the project root:
    python -m backend.pipecat.pipeline

It serves the WebRTC connection that the browser frontend talks to (port 7860).

Languages: speech to text detects the language of every sentence. The AI answers
in that language, and text to speech speaks the language of the reply text.

Greeting: a fixed line, synthesized once and played from a cached file when the
caller connects (see greeting.py), so it starts at once and costs nothing per call.
"""

import asyncio
import hashlib
import os
import secrets
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from loguru import logger
from pydantic import BaseModel as _BaseModel
from starlette.middleware.gzip import GZipMiddleware
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import EndFrame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frameworks.langchain import LangchainProcessor
from pipecat.runner.run import app as runner_app  # pipecat's web server (port 7860)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.livekit.transport import LiveKitParams
from pipecat.turns.user_start import (
    TranscriptionUserTurnStartStrategy,
    VADUserTurnStartStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner
from pipecat_gnani import GnaniTTSService

from backend.db.connection import get_session, init_db
from backend.Graph.workflow import VoiceGraph
from backend.nodes.agent_runner import warm_up
from backend.pipecat.call_control import CallLifecycleMonitor
from backend.pipecat.greeting import (
    GREETING_TEXT,
    GreetingPlayer,
    warm_audio_cache,
)
from backend.pipecat.idle_nudge import IDLE_SECONDS, IdleNudges
from backend.pipecat.language_tracker import CallLanguage, LanguageTracker
from backend.pipecat.session_cost import SessionCost, TTSUsageCounter
from backend.pipecat.speech_gate import GatedGnaniSTTService, build_deepgram_stt
from backend.pipecat.turn_end import ShortAnswerTurnStop
from backend.services.session_log_service import SessionLogService

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=True)

init_db()  # creates new tables (like voice_sessions) if they don't exist yet


@runner_app.on_event("startup")
async def _startup_warm_up():
    """Pre-load tools, models, and cached greeting before the first caller connects."""
    asyncio.create_task(warm_up())
    gnani_key = os.getenv("GNANI_API_KEY", "")
    if gnani_key:
        asyncio.create_task(
            asyncio.to_thread(warm_audio_cache, GREETING_TEXT, VOICE, AUDIO_OUT_SAMPLE_RATE, gnani_key)
        )


# ---- Sessions view: read saved sessions (the frontend calls these) ----------
# The sessions hold every call's transcript (patient names, phone numbers). When the bot is on the
# internet, set SESSIONS_API_KEY: then only a request with "Authorization: Bearer <key>" gets them.
# Without it (local runs) they are open.
SESSIONS_API_KEY = os.getenv("SESSIONS_API_KEY", "")


def _check_sessions_key(authorization: str | None):
    if not SESSIONS_API_KEY:
        return
    if secrets.compare_digest(authorization or "", f"Bearer {SESSIONS_API_KEY}"):
        return
    from backend.services.auth_service import get_user_from_authorization

    if get_user_from_authorization(authorization) is not None:
        return
    raise HTTPException(status_code=401, detail="Please sign in or provide a valid sessions key")


# Middleware: gzip compression, per-IP rate limits, security headers, response timing, and ETags.
runner_app.add_middleware(GZipMiddleware, minimum_size=500)

_rate_buckets: dict[str, list[float]] = {}
_rate_last_prune: float = 0.0
_AUTH_RATE_LIMIT = 20
_API_RATE_LIMIT = 240


@runner_app.middleware("http")
async def _security_and_perf_middleware(request: Request, call_next):
    global _rate_last_prune
    path = request.url.path
    now = time.monotonic()

    if now - _rate_last_prune > 120.0:
        _rate_last_prune = now
        stale_keys = [k for k, v in _rate_buckets.items() if not v or now - v[-1] >= 60.0]
        for k in stale_keys:
            _rate_buckets.pop(k, None)

    if path.startswith("/api/"):
        client_ip = request.client.host if request.client else "unknown"
        is_auth = path in ("/api/auth/login", "/api/auth/register")
        bucket_key = f"{client_ip}:{'auth' if is_auth else 'api'}"
        limit = _AUTH_RATE_LIMIT if is_auth else _API_RATE_LIMIT
        hits = [t for t in _rate_buckets.get(bucket_key, []) if now - t < 60.0]
        if len(hits) >= limit:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please wait a minute and try again."},
            )
        hits.append(now)
        _rate_buckets[bucket_key] = hits

    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "microphone=(self), camera=()")
    response.headers["X-Response-Time-Ms"] = str(elapsed_ms)

    if request.method == "GET" and response.status_code == 200 and path in ("/api/doctors", "/api/sessions"):
        body_chunks = []
        async for chunk in response.body_iterator:
            body_chunks.append(chunk)
        body = b"".join(body_chunks)
        etag = f'"{hashlib.md5(body).hexdigest()}"'
        if request.headers.get("if-none-match") == etag:
            return Response(
                status_code=304,
                headers={
                    "ETag": etag,
                    "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "DENY",
                    "X-Response-Time-Ms": str(elapsed_ms),
                },
            )
        return Response(
            content=body,
            status_code=response.status_code,
            media_type=response.media_type,
            headers={**dict(response.headers), "ETag": etag},
        )

    return response


@runner_app.get("/api/voices")
def api_list_voices(authorization: str | None = Header(default=None)):
    """Return all Gnani timbre-v3.0 voices supported by TTS."""
    _check_sessions_key(authorization)
    from pipecat_gnani import TIMBRE_V30_VOICES

    return {"default": VOICE, "voices": sorted(TIMBRE_V30_VOICES)}


class _VoicePreviewBody(_BaseModel):
    voice: str
    text: str = "Hello, thank you for calling. How can I help you today?"


@runner_app.post("/api/voices/preview")
def api_preview_voice(body: _VoicePreviewBody, authorization: str | None = Header(default=None)):
    """Return a cached WAV preview clip for a selected Gnani voice."""
    _check_sessions_key(authorization)
    import io
    import wave
    from pipecat_gnani import TIMBRE_V30_VOICES

    voice = (body.voice or VOICE).strip()
    if voice not in TIMBRE_V30_VOICES:
        raise HTTPException(status_code=400, detail=f"Unsupported voice: {voice}")
    gnani_key = os.getenv("GNANI_API_KEY", "").strip()
    if not gnani_key:
        raise HTTPException(status_code=503, detail="GNANI_API_KEY is not configured")

    sample = (body.text or "").strip()[:160] or "Hello, thank you for calling. How can I help you today?"
    from backend.pipecat.greeting import load_greeting_audio

    pcm = load_greeting_audio(sample, voice, AUDIO_OUT_SAMPLE_RATE, gnani_key)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(AUDIO_OUT_SAMPLE_RATE)
        wf.writeframes(pcm)
    return Response(content=buf.getvalue(), media_type="audio/wav")


@runner_app.get("/api/sessions")
def list_sessions(
    response: Response,
    limit: int = 50,
    offset: int = 0,
    paginated: bool = False,
    authorization: str | None = Header(default=None),
):
    """The latest sessions, newest first, with optional limit/offset pagination."""
    _check_sessions_key(authorization)
    safe_limit = max(1, min(limit, 200))
    safe_offset = max(0, offset)
    with get_session() as db:
        svc = SessionLogService(db)
        items = svc.list_sessions(limit=safe_limit, offset=safe_offset)
        total = svc.count_sessions()
    response.headers["X-Total-Count"] = str(total)
    if paginated:
        return {
            "items": items,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "has_more": safe_offset + len(items) < total,
        }
    return items


@runner_app.get("/api/sessions/slo")
def sessions_slo(limit: int = 10, authorization: str | None = Header(default=None)):
    """Per-turn-type (zero-LLM, LLM no-tool, LLM + tool) and per-model p50/p90/p95 SLOs."""
    _check_sessions_key(authorization)
    with get_session() as db:
        return SessionLogService(db).get_slo_summary(limit_sessions=limit)


@runner_app.get("/api/sessions/{session_id}")
def session_details(session_id: int, authorization: str | None = Header(default=None)):
    """One session with every response: conversation, tools, latency and cost."""
    _check_sessions_key(authorization)
    with get_session() as db:
        details = SessionLogService(db).get_session(session_id)
    if details is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return details


@runner_app.get("/webhooks/whatsapp")
def verify_whatsapp_webhook(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
):
    """Meta WhatsApp Cloud API webhook verification handshake (zero-restart, reads DB verify tokens)."""
    if hub_mode != "subscribe" or not hub_verify_token:
        raise HTTPException(status_code=403, detail="Invalid webhook verification request")

    allowed_tokens: set[str] = set()
    env_token = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
    if env_token:
        allowed_tokens.add(env_token)
    try:
        import json as _json
        from backend.models.integration_config import IntegrationConfig

        with get_session() as db:
            rows = db.query(IntegrationConfig).filter(IntegrationConfig.channel == "whatsapp").all()
            for row in rows:
                cfg = _json.loads(row.config_json or "{}")
                vt = str(cfg.get("verify_token") or "").strip()
                if vt:
                    allowed_tokens.add(vt)
    except Exception as error:  # noqa: BLE001
        logger.warning("Could not read WhatsApp verify tokens ({}).", error)

    if any(secrets.compare_digest(hub_verify_token, token) for token in allowed_tokens):
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Verify token mismatch")


@runner_app.post("/webhooks/whatsapp")
async def receive_whatsapp_webhook(request: Request):
    """Receive incoming Meta WhatsApp Cloud API messages and delivery statuses."""
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        payload = {}
    entries = payload.get("entry") if isinstance(payload, dict) else []
    logger.info("WhatsApp webhook received ({} entries).", len(entries) if isinstance(entries, list) else 0)
    return {"status": "ok"}


@runner_app.get("/api/integrations/inbound/lookup")
def api_inbound_lookup(phone_number: str, authorization: str | None = Header(default=None)):
    """Resolve an active clinic's inbound integration by dialed phone number without restarting."""
    _check_sessions_key(authorization)
    from backend.services.integrations_service import find_inbound_by_phone

    match = find_inbound_by_phone(phone_number)
    if match is None:
        raise HTTPException(status_code=404, detail="No enabled inbound integration for this number")
    return {"found": True, **match}


@runner_app.get("/api/callbacks")
def list_callbacks(authorization: str | None = Header(default=None)):
    """Pending and completed human callback requests, newest first."""
    _check_sessions_key(authorization)
    from backend.models.callback_request import CallbackRequest

    with get_session() as db:
        rows = db.query(CallbackRequest).order_by(CallbackRequest.id.desc()).limit(50).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "phone_number": r.phone_number,
                "reason": r.reason,
                "preferred_time": r.preferred_time,
                "status": r.status,
                "created_at": r.created_at,
            }
            for r in rows
        ]


@runner_app.post("/api/reminders/run")
def trigger_reminders(days_ahead: int = 1, authorization: str | None = Header(default=None)):
    """Trigger outbound appointment reminders for upcoming scheduled visits."""
    _check_sessions_key(authorization)
    from backend.services.reminders import send_upcoming_reminders

    return send_upcoming_reminders(days_ahead=days_ahead)


# ---- Per-clinic Integration Settings API (Inbound / Outbound / WhatsApp) ----
class _IntegrationSaveBody(_BaseModel):
    enabled: bool = False
    config: dict = {}


@runner_app.get("/api/integrations")
def api_get_integrations(authorization: str | None = Header(default=None)):
    """Return per-user Inbound, Outbound, and WhatsApp integration settings."""
    from backend.services.auth_service import get_user_from_authorization
    from backend.services.integrations_service import get_all_integrations

    user = get_user_from_authorization(authorization)
    if user is None:
        _check_sessions_key(authorization)
    return get_all_integrations(user["id"] if user else None)


@runner_app.put("/api/integrations/{channel}")
def api_save_integration(
    channel: str,
    body: _IntegrationSaveBody,
    authorization: str | None = Header(default=None),
):
    """Save Inbound, Outbound, or WhatsApp settings for the signed-in clinic."""
    from backend.services.auth_service import get_user_from_authorization
    from backend.services.integrations_service import save_integration

    user = get_user_from_authorization(authorization)
    if user is None:
        _check_sessions_key(authorization)
    try:
        return save_integration(
            user["id"] if user else None,
            channel,
            enabled=body.enabled,
            config=body.config,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.post("/api/integrations/{channel}/test")
def api_test_integration(channel: str, authorization: str | None = Header(default=None)):
    """Validate credentials for Inbound, Outbound, or WhatsApp."""
    from backend.services.auth_service import get_user_from_authorization
    from backend.services.integrations_service import test_integration

    user = get_user_from_authorization(authorization)
    if user is None:
        _check_sessions_key(authorization)
    try:
        return test_integration(user["id"] if user else None, channel)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.get("/api/telephony/status")
def api_telephony_status(authorization: str | None = Header(default=None)):
    """Return LiveKit SIP inbound & outbound readiness."""
    _check_sessions_key(authorization)
    from backend.services.telephony import get_telephony_status

    return get_telephony_status()


class _OutboundCallBody(_BaseModel):
    to_number: str
    caller_name: str = ""
    purpose: str = ""


@runner_app.post("/api/telephony/outbound")
async def api_outbound_call(body: _OutboundCallBody, authorization: str | None = Header(default=None)):
    """Place an immediate outbound SIP call via LiveKit Cloud."""
    _check_sessions_key(authorization)
    from backend.services.telephony import place_outbound_call

    try:
        return await place_outbound_call(
            to_number=body.to_number,
            caller_name=body.caller_name,
            purpose=body.purpose,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class _WhatsAppSendBody(_BaseModel):
    event: str = "scheduled"  # scheduled | rescheduled | cancelled
    phone_number: str
    patient_name: str = ""
    doctor_name: str = ""
    appointment_date: str = ""
    appointment_id: int | None = None
    message: str = ""


@runner_app.post("/api/whatsapp/send")
def api_whatsapp_send(body: _WhatsAppSendBody, authorization: str | None = Header(default=None)):
    """Send a WhatsApp update for scheduled, rescheduled, or cancelled appointments.

    Can be invoked directly or registered as a Custom Tool for the voice agent.
    Dispatches to NOTIFY_WEBHOOK_URL and/or Twilio WhatsApp when configured.
    """
    _check_sessions_key(authorization)
    from backend.services.knowledge_service import get_active_agent
    from backend.services.notifications import notify_appointment_event

    event = (body.event or "scheduled").strip().lower()
    if event not in {"scheduled", "rescheduled", "cancelled", "booked"}:
        raise HTTPException(status_code=400, detail="event must be scheduled, rescheduled, or cancelled")
    if event == "booked":
        event = "scheduled"

    digits = "".join(ch for ch in (body.phone_number or "") if ch.isdigit())
    if len(digits) == 10:
        to_number = f"+91{digits}"
    elif digits:
        to_number = f"+{digits}"
    else:
        raise HTTPException(status_code=400, detail="A valid phone_number is required")

    active = get_active_agent()
    hospital = active["business_name"] if active else os.getenv("HOSPITAL_NAME", "City Care Hospital")
    patient = body.patient_name.strip() or "Patient"
    doctor_part = f" with {body.doctor_name.strip()}" if body.doctor_name.strip() else ""
    when_part = f" on {body.appointment_date.strip()}" if body.appointment_date.strip() else ""

    if body.message.strip():
        text_body = body.message.strip()
    elif event == "scheduled":
        text_body = f"Hi {patient}, your appointment{doctor_part} at {hospital} is confirmed{when_part}."
    elif event == "rescheduled":
        text_body = f"Hi {patient}, your appointment{doctor_part} at {hospital} has been rescheduled{when_part}."
    else:
        text_body = f"Hi {patient}, your appointment{doctor_part} at {hospital}{when_part} has been cancelled."

    notify_appointment_event(
        event,
        appointment_id=body.appointment_id,
        appointment_date=body.appointment_date,
        patient_phone=to_number,
        message=text_body,
    )

    return {
        "ok": True,
        "success": True,
        "event": event,
        "to": to_number,
        "message": text_body,
        "channels": {
            "webhook_configured": bool(os.getenv("NOTIFY_WEBHOOK_URL", "").strip()),
            "twilio_configured": bool(os.getenv("TWILIO_ACCOUNT_SID", "").strip()),
        },
    }


@runner_app.post("/api/telephony/transfer")
async def transfer_call(
    room_name: str = "",
    participant_identity: str = "",
    target_number: str = "",
    caller_name: str = "",
    caller_phone: str = "",
    reason: str = "Caller requested human handoff",
    authorization: str | None = Header(default=None),
):
    """Warm-transfer an active LiveKit SIP call to the hospital front desk.

    If it's a browser test call or SIP isn't configured, logs a priority
    callback request so staff still receive the handoff immediately.
    """
    _check_sessions_key(authorization)
    from backend.services.telephony import transfer_sip_call

    if room_name and participant_identity:
        result = await transfer_sip_call(room_name, participant_identity, target_number)
        if result.get("ok"):
            return result

    # Graceful fallback for web calls / unconfigured SIP: queue a human handoff callback off the event loop.
    def _create_handoff_callback() -> int:
        from backend.db.connection import get_session
        from backend.models.callback_request import CallbackRequest

        with get_session() as db:
            cb = CallbackRequest(
                name=(caller_name or "Web Caller").strip(),
                phone_number=(caller_phone or target_number or "Browser Call").strip(),
                reason=(reason or "Caller requested human handoff").strip(),
                status="pending",
            )
            db.add(cb)
            db.commit()
            return cb.id

    try:
        cb_id = await asyncio.to_thread(_create_handoff_callback)
        return {
            "ok": True,
            "mode": "callback_handoff",
            "callback_id": cb_id,
            "message": f"Handed off to human front desk (Callback #{cb_id} added to Pending callbacks).",
        }
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "message": f"Could not create handoff request: {error}"}


# ---- Agent Profiles & Knowledge Base (multi-service support) ----------------
class _AgentCreateBody(_BaseModel):
    business_name: str
    agent_name: str
    business_type: str = "hospital"
    greeting_text: str = ""
    custom_instructions: str = ""
    voice: str = "Avinash"
    activate: bool = True


class _KnowledgeCreateBody(_BaseModel):
    title: str
    content: str
    category: str = "faq"


# ---- User Auth API (Sign Up / Sign In to create & manage agents) ----
class _RegisterBody(_BaseModel):
    email: str
    password: str
    phone: str = ""
    hospital_name: str = ""
    full_name: str = ""


class _LoginBody(_BaseModel):
    email: str
    password: str


@runner_app.post("/api/auth/register")
def api_auth_register(body: _RegisterBody):
    """Create a user account and return a signed bearer token."""
    from backend.services.auth_service import register_user

    try:
        return register_user(
            email=body.email,
            password=body.password,
            phone=body.phone,
            hospital_name=body.hospital_name,
            full_name=body.full_name,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.post("/api/auth/login")
def api_auth_login(body: _LoginBody):
    """Sign in with email & password and return a signed bearer token."""
    from backend.services.auth_service import authenticate_user

    result = authenticate_user(email=body.email, password=body.password)
    if result is None:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    return result


@runner_app.get("/api/auth/me")
def api_auth_me(authorization: str | None = Header(default=None)):
    """Return the currently signed-in user from the Authorization bearer token."""
    from backend.services.auth_service import get_user_from_authorization

    user = get_user_from_authorization(authorization)
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in.")
    return user


@runner_app.get("/api/agents")
def api_list_agents(authorization: str | None = Header(default=None)):
    """List agent profiles (scoped to the signed-in user when authenticated)."""
    from backend.services.auth_service import get_user_from_authorization
    from backend.services.knowledge_service import list_agents

    user = get_user_from_authorization(authorization)
    if user is None:
        _check_sessions_key(authorization)
        return list_agents()
    return list_agents(owner_id=user["id"])


@runner_app.post("/api/agents")
def api_create_agent(body: _AgentCreateBody, authorization: str | None = Header(default=None)):
    """Create (and optionally activate) a custom-named agent (requires sign-in when no admin key)."""
    from backend.services.auth_service import get_user_from_authorization
    from backend.services.knowledge_service import create_agent

    user = get_user_from_authorization(authorization)
    if user is None:
        _check_sessions_key(authorization)

    try:
        return create_agent(
            business_name=body.business_name,
            agent_name=body.agent_name,
            business_type=body.business_type,
            greeting_text=body.greeting_text,
            custom_instructions=body.custom_instructions,
            voice=body.voice,
            activate=body.activate,
            owner_id=user["id"] if user is not None else None,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.post("/api/agents/{agent_id}/activate")
def api_activate_agent(agent_id: int, authorization: str | None = Header(default=None)):
    """Set which agent profile is active for new calls."""
    _check_sessions_key(authorization)
    from backend.services.knowledge_service import activate_agent

    agent = activate_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent profile not found")
    return agent


@runner_app.get("/api/agents/{agent_id}/knowledge")
def api_list_knowledge(agent_id: int, authorization: str | None = Header(default=None)):
    """List knowledge base entries for an agent profile."""
    _check_sessions_key(authorization)
    from backend.services.knowledge_service import list_knowledge_entries

    return list_knowledge_entries(agent_id)


@runner_app.post("/api/agents/{agent_id}/knowledge")
def api_add_knowledge(agent_id: int, body: _KnowledgeCreateBody, authorization: str | None = Header(default=None)):
    """Add a FAQ / pricing / policy / directions entry to an agent's knowledge base."""
    _check_sessions_key(authorization)
    from backend.services.knowledge_service import add_knowledge_entry

    try:
        return add_knowledge_entry(agent_id, title=body.title, content=body.content, category=body.category)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class _AgentUpdateBody(_BaseModel):
    business_name: str | None = None
    agent_name: str | None = None
    business_type: str | None = None
    greeting_text: str | None = None
    custom_instructions: str | None = None
    voice: str | None = None


class _KnowledgeUpdateBody(_BaseModel):
    title: str | None = None
    content: str | None = None
    category: str | None = None


@runner_app.patch("/api/agents/{agent_id}")
def api_update_agent(agent_id: int, body: _AgentUpdateBody, authorization: str | None = Header(default=None)):
    """Edit an existing agent profile's name, business, greeting, or instructions."""
    _check_sessions_key(authorization)
    from backend.services.knowledge_service import update_agent

    try:
        updated = update_agent(
            agent_id,
            business_name=body.business_name,
            agent_name=body.agent_name,
            business_type=body.business_type,
            greeting_text=body.greeting_text,
            custom_instructions=body.custom_instructions,
            voice=body.voice,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Agent profile not found")
    return updated


@runner_app.patch("/api/knowledge/{entry_id}")
def api_update_knowledge(entry_id: int, body: _KnowledgeUpdateBody, authorization: str | None = Header(default=None)):
    """Edit an existing knowledge base entry."""
    _check_sessions_key(authorization)
    from backend.services.knowledge_service import update_knowledge_entry

    try:
        updated = update_knowledge_entry(
            entry_id,
            title=body.title,
            content=body.content,
            category=body.category,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    return updated


@runner_app.delete("/api/knowledge/{entry_id}")
def api_delete_knowledge(entry_id: int, authorization: str | None = Header(default=None)):
    """Delete a knowledge base entry."""
    _check_sessions_key(authorization)
    from backend.services.knowledge_service import delete_knowledge_entry

    if not delete_knowledge_entry(entry_id):
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    return {"ok": True}


# ---- Custom Tool Integrations API (HTTP / webhook tools per agent) ----
class _CustomToolCreateBody(_BaseModel):
    name: str
    description: str
    url: str
    method: str = "POST"
    headers: dict = {}
    parameters: list[dict] = []
    timeout_seconds: int = 10
    enabled: bool = True


class _CustomToolUpdateBody(_BaseModel):
    name: str | None = None
    description: str | None = None
    url: str | None = None
    method: str | None = None
    headers: dict | None = None
    parameters: list[dict] | None = None
    timeout_seconds: int | None = None
    enabled: bool | None = None


class _CustomToolTestBody(_BaseModel):
    arguments: dict = {}


@runner_app.get("/api/mcp/tools")
async def api_list_mcp_tools(authorization: str | None = Header(default=None)):
    """List live tools currently connected from the MCP server."""
    _check_sessions_key(authorization)
    from backend.mcp_client.client import MCP_SERVER_URL, get_mcp_tools

    try:
        tools = await get_mcp_tools()
    except Exception as error:  # noqa: BLE001
        return {"connected": False, "server_url": MCP_SERVER_URL, "error": str(error), "tools": []}

    items = []
    for t in tools:
        schema = getattr(t, "args_schema", None)
        props = []
        if schema is not None and hasattr(schema, "model_fields"):
            for fname, finfo in schema.model_fields.items():
                props.append(
                    {
                        "name": fname,
                        "required": finfo.is_required(),
                    }
                )
        items.append(
            {
                "name": t.name,
                "description": (t.description or "").strip(),
                "parameters": props,
            }
        )
    return {"connected": True, "server_url": MCP_SERVER_URL, "tools": items}


@runner_app.get("/api/agents/{agent_id}/tools")
def api_list_custom_tools(agent_id: int, authorization: str | None = Header(default=None)):
    """List custom HTTP/webhook tools attached to an agent profile."""
    _check_sessions_key(authorization)
    from backend.services.custom_tools_service import list_custom_tools

    return list_custom_tools(agent_id)


@runner_app.post("/api/agents/{agent_id}/tools")
def api_create_custom_tool(agent_id: int, body: _CustomToolCreateBody, authorization: str | None = Header(default=None)):
    """Create a custom HTTP/webhook tool for an agent profile."""
    _check_sessions_key(authorization)
    from backend.services.custom_tools_service import create_custom_tool

    try:
        return create_custom_tool(
            agent_id,
            name=body.name,
            description=body.description,
            url=body.url,
            method=body.method,
            headers=body.headers,
            parameters=body.parameters,
            timeout_seconds=body.timeout_seconds,
            enabled=body.enabled,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.patch("/api/tools/{tool_id}")
def api_update_custom_tool(tool_id: int, body: _CustomToolUpdateBody, authorization: str | None = Header(default=None)):
    """Update or toggle a custom HTTP/webhook tool."""
    _check_sessions_key(authorization)
    from backend.services.custom_tools_service import update_custom_tool

    try:
        updated = update_custom_tool(
            tool_id,
            name=body.name,
            description=body.description,
            url=body.url,
            method=body.method,
            headers=body.headers,
            parameters=body.parameters,
            timeout_seconds=body.timeout_seconds,
            enabled=body.enabled,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Custom tool not found")
    return updated


@runner_app.delete("/api/tools/{tool_id}")
def api_delete_custom_tool(tool_id: int, authorization: str | None = Header(default=None)):
    """Delete a custom HTTP/webhook tool."""
    _check_sessions_key(authorization)
    from backend.services.custom_tools_service import delete_custom_tool

    if not delete_custom_tool(tool_id):
        raise HTTPException(status_code=404, detail="Custom tool not found")
    return {"ok": True}


@runner_app.post("/api/tools/{tool_id}/test")
async def api_test_custom_tool(tool_id: int, body: _CustomToolTestBody, authorization: str | None = Header(default=None)):
    """Execute a custom HTTP/webhook tool immediately with sample arguments."""
    _check_sessions_key(authorization)
    from backend.services.custom_tools_service import execute_custom_tool, get_custom_tool

    spec = get_custom_tool(tool_id)
    if spec is None:
        raise HTTPException(status_code=404, detail="Custom tool not found")
    return await execute_custom_tool(spec, body.arguments)


# ---- Dashboard API (Phase 1: overview, bookings, callbacks, doctors & slots) ----
class _CallbackStatusBody(_BaseModel):
    status: str


class _DepartmentBody(_BaseModel):
    name: str


class _DoctorBody(_BaseModel):
    name: str
    department_id: int


class _SlotsBody(_BaseModel):
    date: str
    start_time: str = "09:00"
    end_time: str = "12:00"
    slot_minutes: int = 30


@runner_app.get("/api/dashboard/overview")
def api_dashboard_overview(authorization: str | None = Header(default=None)):
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import get_overview

    return get_overview()


@runner_app.get("/api/bookings")
def api_list_bookings(
    response: Response,
    status: str = "",
    doctor_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
    paginated: bool = False,
    authorization: str | None = Header(default=None),
):
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import count_bookings, list_bookings

    safe_limit = max(1, min(limit, 200))
    safe_offset = max(0, offset)
    items = list_bookings(status=status, doctor_id=doctor_id, limit=safe_limit, offset=safe_offset)
    total = count_bookings(status=status, doctor_id=doctor_id)
    response.headers["X-Total-Count"] = str(total)
    if paginated:
        return {
            "items": items,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "has_more": safe_offset + len(items) < total,
        }
    return items


@runner_app.patch("/api/bookings/{booking_id}/cancel")
def api_cancel_booking(booking_id: int, authorization: str | None = Header(default=None)):
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import cancel_booking

    result = cancel_booking(booking_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    return result


@runner_app.patch("/api/callbacks/{callback_id}")
def api_update_callback(
    callback_id: int,
    body: _CallbackStatusBody,
    authorization: str | None = Header(default=None),
):
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import update_callback_status

    try:
        result = update_callback_status(callback_id, body.status)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if result is None:
        raise HTTPException(status_code=404, detail="Callback request not found")
    return result


@runner_app.get("/api/doctors")
def api_list_doctors(authorization: str | None = Header(default=None)):
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import list_departments_and_doctors

    return list_departments_and_doctors()


@runner_app.post("/api/departments")
def api_create_department(body: _DepartmentBody, authorization: str | None = Header(default=None)):
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import create_department

    try:
        return create_department(body.name)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.post("/api/doctors")
def api_create_doctor(body: _DoctorBody, authorization: str | None = Header(default=None)):
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import create_doctor

    try:
        return create_doctor(body.name, body.department_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class _DoctorUpdateBody(_BaseModel):
    name: str | None = None
    department_id: int | None = None


class _DoctorLeaveBody(_BaseModel):
    start_date: str
    end_date: str
    reason: str = "On Leave"


@runner_app.patch("/api/doctors/{doctor_id}")
def api_update_doctor(doctor_id: int, body: _DoctorUpdateBody, authorization: str | None = Header(default=None)):
    """Update a doctor's name or department."""
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import update_doctor

    try:
        updated = update_doctor(doctor_id, name=body.name, department_id=body.department_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return updated


@runner_app.delete("/api/doctors/{doctor_id}")
def api_delete_doctor(doctor_id: int, authorization: str | None = Header(default=None)):
    """Delete a doctor (blocked if they have active scheduled appointments)."""
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import delete_doctor

    try:
        ok = delete_doctor(doctor_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if not ok:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return {"ok": True}


@runner_app.post("/api/doctors/{doctor_id}/leaves")
def api_add_doctor_leave(doctor_id: int, body: _DoctorLeaveBody, authorization: str | None = Header(default=None)):
    """Mark a doctor as on leave for a date range."""
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import add_doctor_leave

    try:
        return add_doctor_leave(
            doctor_id,
            start_date=body.start_date,
            end_date=body.end_date,
            reason=body.reason,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.delete("/api/leaves/{leave_id}")
def api_delete_doctor_leave(leave_id: int, authorization: str | None = Header(default=None)):
    """Remove a doctor leave entry."""
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import delete_doctor_leave

    if not delete_doctor_leave(leave_id):
        raise HTTPException(status_code=404, detail="Leave entry not found")
    return {"ok": True}


@runner_app.post("/api/doctors/{doctor_id}/slots")
def api_generate_slots(
    doctor_id: int,
    body: _SlotsBody,
    authorization: str | None = Header(default=None),
):
    _check_sessions_key(authorization)
    from backend.services.dashboard_service import generate_slots_for_date

    try:
        return generate_slots_for_date(
            doctor_id=doctor_id,
            date_str=body.date,
            start_time=body.start_time,
            end_time=body.end_time,
            slot_minutes=body.slot_minutes,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

# The languages callers are likely to speak. Gnani speech-to-text detects which one
# is used in every sentence (2 to 4 codes). The ORDER matters: with Telugu first,
# Gnani wrote English sentences in Telugu letters. English first was the most
# accurate in tests. Add more if you need them, for example "ta-IN" for Tamil.
LIKELY_LANGUAGES = ["en-IN", "hi-IN", "te-IN"]

VOICE = "Avinash"  # every timbre-v3.0 voice speaks all languages
AUDIO_OUT_SAMPLE_RATE = int(os.getenv("AUDIO_OUT_SAMPLE_RATE", "16000"))  # 16 kHz = 33% fewer bytes than 24 kHz
COST_UPDATE_SECONDS = 2.5  # how often the browser gets the session cost
# Seconds of silence before the voice detector says the caller stopped speaking.
VAD_STOP_SECS = float(os.getenv("VAD_STOP_SECS", "0.28"))
# Max silence Smart Turn v3 waits on an ambiguous pause.
SMART_TURN_STOP_SECS = float(os.getenv("SMART_TURN_STOP_SECS", "0.45"))
# Balanced for laptop/mobile mics: picks up normal speech reliably without hair-trigger pops.
VAD_START_SECS = float(os.getenv("VAD_START_SECS", "0.12"))
VAD_CONFIDENCE = float(os.getenv("VAD_CONFIDENCE", "0.55"))
VAD_MIN_VOLUME = float(os.getenv("VAD_MIN_VOLUME", "0.30"))
# Backend noise cancellation filter ("rnnoise" requires `pip install "pipecat-ai[rnnoise]"`).
NOISE_CANCELLATION = os.getenv("NOISE_CANCELLATION", "").strip().lower()


def _build_audio_in_filter():
    """Return the configured backend audio input filter, or None if disabled/unavailable."""
    if not NOISE_CANCELLATION:
        return None
    if NOISE_CANCELLATION == "rnnoise":
        try:
            import pyrnnoise  # noqa: F401
            from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter

            logger.info("Enabling RNNoise backend audio input filter")
            return RNNoiseFilter()
        except ImportError:
            logger.warning(
                "NOISE_CANCELLATION=rnnoise requested, but pyrnnoise is not installed "
                '(install with `pip install "pipecat-ai[rnnoise]"`). Continuing without it.'
            )
            return None
    logger.warning("Unknown NOISE_CANCELLATION=%r; continuing without a backend audio filter.", NOISE_CANCELLATION)
    return None


def log_session_cost(summary: dict):
    """One log line with the total of a finished session."""
    llm, tts, stt = summary["llm"], summary["tts"], summary["stt"]
    logger.info(
        "Session cost: Rs {:.4f} in {}s | LLM Rs {:.4f} ({} input / {} output tokens) | "
        "TTS Rs {:.4f} ({} characters) | STT Rs {:.4f} ({}s sent of {}s heard)",
        summary["total_rupees"], summary["seconds"],
        llm["rupees"], llm["input_tokens"], llm["output_tokens"],
        tts["rupees"], tts["characters"],
        stt["rupees"], stt["seconds_sent"], stt["seconds_heard"],
    )


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    """Build the voice pipeline and run it until the caller leaves."""
    gnani_key = os.environ["GNANI_API_KEY"]
    deepgram_key = os.getenv("DEEPGRAM_API_KEY", "").strip()
    stt_provider = os.getenv("STT_PROVIDER", "deepgram" if deepgram_key else "gnani").strip().lower()

    if stt_provider == "deepgram" and deepgram_key:
        logger.info("Using Deepgram STT ({})", os.getenv("DEEPGRAM_MODEL", "nova-3"))
        stt = build_deepgram_stt(
            api_key=deepgram_key,
            model=os.getenv("DEEPGRAM_MODEL", "nova-3"),
            language=os.getenv("DEEPGRAM_LANGUAGE", "multi"),
            endpointing_ms=int(os.getenv("DEEPGRAM_ENDPOINTING_MS", "150")),
        )
    else:
        # Only sends audio while the caller speaks (speech-to-text is billed per second).
        stt = GatedGnaniSTTService(
            api_key=gnani_key,
            settings=GatedGnaniSTTService.Settings(
                model="prisma-v3.0",
                language="indic-auto",  # detect the language of each sentence
                language_candidates=LIKELY_LANGUAGES,
                # English words stay in English letters. Without it, short English like
                # "Yes, please" came back in Hindi letters and the bot answered in Hindi.
                format="codemix",
            ),
        )
    from backend.services.knowledge_service import get_active_agent

    active_agent = get_active_agent()
    call_greeting = (active_agent or {}).get("greeting_text") or GREETING_TEXT
    call_voice = (active_agent or {}).get("voice") or VOICE

    tts = GnaniTTSService(
        api_key=gnani_key,
        settings=GnaniTTSService.Settings(
            model="timbre-v3.0",
            voice=call_voice,
            language="auto",  # speak the language the reply text is written in
        ),
    )

    # Counts what this session costs (shown in the browser, logged at the end).
    session = SessionCost(stt=stt)
    tts_counter = TTSUsageCounter(session)

    # Plays the cached greeting using the active agent's greeting text and voice.
    greeting = GreetingPlayer(voice=call_voice, sample_rate=AUDIO_OUT_SAMPLE_RATE, api_key=gnani_key, text=call_greeting)

    # Remembers the language of the caller's latest sentence. The graph reads it,
    # so the AI model answers in the same language.
    call_language = CallLanguage()
    language_tracker = LanguageTracker(call_language)

    # Sends the caller's sentence to the graph as {"input": text} and passes the
    # reply on to text to speech.
    graph = VoiceGraph(get_language=lambda: call_language.code, session=session)
    graph_processor = LangchainProcessor(chain=graph, transcript_key="input")
    # Filler lines ("Let me see what's free.") play from the local PCM cache at 0 ms / ₹0 when
    # cached, otherwise they are spoken at once as their own utterance.
    async def speak_filler(text: str):
        if await greeting.play_cached(text):
            return
        await graph_processor.push_frame(TTSSpeakFrame(text))

    graph.speak = speak_filler

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        # stop_secs: silence before the caller counts as finished. Lower answers
        # sooner; too low cuts a caller off when they pause mid-sentence.
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(
                params=VADParams(
                    confidence=VAD_CONFIDENCE,
                    start_secs=VAD_START_SECS,
                    stop_secs=VAD_STOP_SECS,
                    min_volume=VAD_MIN_VOLUME,
                )
            ),
            # Explicit barge-in (VAD + transcript start) and Smart Turn v3 endpointing
            # with fast completion for short answers (see turn_end.py).
            user_turn_strategies=UserTurnStrategies(
                start=[VADUserTurnStartStrategy(), TranscriptionUserTurnStartStrategy()],
                stop=[
                    ShortAnswerTurnStop(
                        turn_analyzer=LocalSmartTurnAnalyzerV3(
                            params=SmartTurnParams(stop_secs=SMART_TURN_STOP_SECS)
                        ),
                        get_last_bot_reply=lambda: graph._last_reply,
                        get_expected_type=lambda: graph._expected_type,
                    )
                ],
            ),
            # Silence after the bot stopped speaking: see on_user_turn_idle below.
            user_idle_timeout=IDLE_SECONDS,
        ),
    )

    # Tracks bot speaking state (prevents idle nudges while speaking) and hangs up after "bye".
    call_monitor = CallLifecycleMonitor()
    graph.on_farewell = call_monitor.request_hangup_after_reply

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            language_tracker,
            user_aggregator,
            graph_processor,
            tts,
            greeting,
            tts_counter,
            transport.output(),
            call_monitor,
            assistant_aggregator,
        ]
    )
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_out_sample_rate=AUDIO_OUT_SAMPLE_RATE,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    caller = {"id": f"web-client-{uuid.uuid4().hex[:10]}"}  # unique per call; updated on connect
    cost_updates = []  # the task that sends the cost to the browser

    async def send_costs():
        """Send the session cost to the browser every second until the call ends."""
        while True:
            await worker.rtvi.send_server_message(session.summary())
            await asyncio.sleep(COST_UPDATE_SECONDS)

    # "Are you still there?" when the caller says nothing for IDLE_SECONDS.
    nudges = IdleNudges()

    @user_aggregator.event_handler("on_user_turn_started")
    async def on_user_turn_started(aggregator, strategy):
        nudges.reset()

    async def hang_up_after_goodbye():
        logger.info("Caller said goodbye — ending call after farewell reply")
        await asyncio.sleep(0.4)  # let the tail of the goodbye audio finish playing
        await worker.queue_frames([EndFrame()])

    call_monitor._on_hangup = hang_up_after_goodbye

    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(aggregator):
        if graph.busy or call_monitor.bot_speaking:
            return  # the bot is still thinking or speaking; the caller is not silent
        line = nudges.next_line(call_language.code)
        if line:
            # Once the line is spoken, the bot stops speaking again and the silence timer restarts.
            await worker.queue_frames([TTSSpeakFrame(line)])

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        # The browser is ready to show messages, so the greeting reaches the chat.
        logger.info("Client ready - playing the greeting")
        if not await greeting.play():
            # No cached audio and Gnani could not make it: speak the text normally.
            await worker.queue_frames([TTSSpeakFrame(greeting.text)])
        # Tell the graph the greeting was said, so the model doesn't greet again.
        await graph.remember_greeting(caller["id"], greeting.text)
        cost_updates.append(asyncio.create_task(send_costs()))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        # Append a unique suffix per call so closing and reopening the app never reuses a
        # previous call's LangGraph thread_id (name, phone number, conversation history).
        raw_id = getattr(client, "id", None) or getattr(client, "participant_id", None) or "web-client"
        caller["id"] = f"{raw_id}-{uuid.uuid4().hex[:10]}"
        await session.start(caller["id"])  # the session starts when Start is clicked
        graph_processor.set_participant_id(caller["id"])

        # Verified LiveKit SIP Caller ID: pre-load returning patient so Mia skips asking for phone.
        from backend.services.telephony import extract_caller_phone, lookup_returning_caller

        sip_phone = extract_caller_phone(client)
        if sip_phone:
            returning = await asyncio.to_thread(lookup_returning_caller, sip_phone)
            if returning:
                logger.info("SIP returning caller recognized: {}", returning["patient_name"])
                from backend.services.call_state_service import CallStateService

                def _seed_state():
                    with get_session() as db:
                        CallStateService(db).update_state(caller["id"], **returning)

                try:
                    await asyncio.to_thread(_seed_state)
                except Exception as error:  # noqa: BLE001
                    logger.warning("Could not seed returning caller state ({}).", error)

    finalized = {"done": False}

    async def _finalize_call():
        if finalized["done"]:
            return
        finalized["done"] = True
        for task in cost_updates:
            task.cancel()
        log_session_cost(session.summary())
        await session.end()
        await graph.save_record(caller["id"])  # the record of the call goes to the database once

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await _finalize_call()
        await runner.cancel()

    try:
        await runner.run()
    finally:
        await _finalize_call()


async def bot(runner_args: RunnerArguments):
    """Entry point called by the Pipecat runner for every browser connection."""
    audio_in_filter = _build_audio_in_filter()
    transport_params = {
        # The voice detector runs once in the user aggregator (see run_bot); adding a
        # second SileroVADAnalyzer here wastes CPU and memory on small containers.
        "livekit": lambda: LiveKitParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_filter=audio_in_filter,
        ),
        # "webrtc" is the browser connection (SmallWebRTC).
        # The voice detector is in the user aggregator (see run_bot); TransportParams
        # has no vad_analyzer setting in this pipecat version.
        "webrtc": lambda: TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_filter=audio_in_filter,
        ),
    }
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
