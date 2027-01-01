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


def current_user(authorization: str | None) -> dict:
    """Resolve the authenticated tenant user from Authorization Bearer token (401 otherwise)."""
    from backend.services.auth_service import get_user_from_authorization

    user = get_user_from_authorization(authorization)
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in with a valid access token")
    return user


def _check_sessions_key(authorization: str | None):
    if not SESSIONS_API_KEY:
        return
    if secrets.compare_digest(authorization or "", f"Bearer {SESSIONS_API_KEY}"):
        return
    from backend.services.auth_service import get_user_from_authorization

    if get_user_from_authorization(authorization) is not None:
        return
    raise HTTPException(status_code=401, detail="Please sign in or provide a valid sessions key")


def _owned_agent_or_404(user: dict, agent_id: int) -> dict:
    from backend.services.knowledge_service import get_owned_agent

    agent = get_owned_agent(user["id"], agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent profile not found")
    return agent


def _owned_knowledge_or_404(user: dict, entry_id: int) -> dict:
    from backend.services.knowledge_service import get_owned_knowledge_entry

    entry = get_owned_knowledge_entry(user["id"], entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    return entry


def _owned_tool_or_404(user: dict, tool_id: int) -> dict:
    from backend.services.custom_tools_service import get_custom_tool
    from backend.services.knowledge_service import get_owned_agent

    spec = get_custom_tool(tool_id)
    if spec is None or get_owned_agent(user["id"], spec["agent_id"]) is None:
        raise HTTPException(status_code=404, detail="Custom tool not found")
    return spec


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
    agent_id: int | None = None,
    authorization: str | None = Header(default=None),
):
    """The latest sessions owned by the signed-in user, newest first."""
    user = current_user(authorization)
    if agent_id is not None:
        _owned_agent_or_404(user, agent_id)
    safe_limit = max(1, min(limit, 200))
    safe_offset = max(0, offset)
    with get_session() as db:
        svc = SessionLogService(db)
        items = svc.list_sessions(limit=safe_limit, offset=safe_offset, owner_id=user["id"], agent_id=agent_id)
        total = svc.count_sessions(owner_id=user["id"], agent_id=agent_id)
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
def sessions_slo(
    limit: int = 10,
    agent_id: int | None = None,
    authorization: str | None = Header(default=None),
):
    """Per-turn-type (zero-LLM, LLM no-tool, LLM + tool) and per-model p50/p90/p95 SLOs."""
    user = current_user(authorization)
    if agent_id is not None:
        _owned_agent_or_404(user, agent_id)
    with get_session() as db:
        return SessionLogService(db).get_slo_summary(
            limit_sessions=limit, owner_id=user["id"], agent_id=agent_id
        )


@runner_app.get("/api/sessions/{session_id}")
def session_details(session_id: int, authorization: str | None = Header(default=None)):
    """One owned session with every response: conversation, tools, latency and cost."""
    user = current_user(authorization)
    with get_session() as db:
        details = SessionLogService(db).get_session(session_id, owner_id=user["id"])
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
    """Receive incoming Meta WhatsApp Cloud API events (verifies signature and number mapping)."""
    import hmac

    raw_body = await request.body()
    app_secret = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    if app_secret:
        sig_header = (request.headers.get("x-hub-signature-256") or "").strip()
        expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if not sig_header or not secrets.compare_digest(sig_header, expected):
            raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        import json as _json

        payload = _json.loads(raw_body.decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        payload = {}
    entries = payload.get("entry") if isinstance(payload, dict) else []
    mapped_count = 0
    if isinstance(entries, list):
        from backend.services.tenant_context import resolve_agent_by_number

        for entry in entries:
            for change in (entry or {}).get("changes") or []:
                value = (change or {}).get("value") or {}
                meta = value.get("metadata") or {}
                business_num = str(meta.get("display_phone_number") or meta.get("phone_number_id") or "")
                if business_num and resolve_agent_by_number("whatsapp", business_num) is not None:
                    mapped_count += 1
    logger.info(
        "WhatsApp webhook received ({} entries, {} mapped).",
        len(entries) if isinstance(entries, list) else 0,
        mapped_count,
    )
    return {"status": "ok", "mapped": mapped_count}


class _ChannelNumberBody(_BaseModel):
    agent_id: int
    channel: str  # phone | sip | whatsapp
    number: str


@runner_app.get("/api/channel-numbers")
def api_list_channel_numbers(authorization: str | None = Header(default=None)):
    """List inbound phone/SIP/WhatsApp number-to-agent mappings for the signed-in user."""
    user = current_user(authorization)
    from backend.models.channel_number import ChannelNumber

    with get_session() as db:
        rows = (
            db.query(ChannelNumber)
            .filter(ChannelNumber.owner_id == user["id"])
            .order_by(ChannelNumber.id.desc())
            .all()
        )
        return [
            {
                "id": r.id,
                "owner_id": r.owner_id,
                "agent_id": r.agent_id,
                "channel": r.channel,
                "number": r.number,
                "created_at": r.created_at,
            }
            for r in rows
        ]


@runner_app.post("/api/channel-numbers")
def api_create_channel_number(body: _ChannelNumberBody, authorization: str | None = Header(default=None)):
    """Map a phone/SIP/WhatsApp number to one of the signed-in user's agents."""
    user = current_user(authorization)
    _owned_agent_or_404(user, body.agent_id)
    channel = (body.channel or "").strip().lower()
    if channel not in ("phone", "sip", "whatsapp"):
        raise HTTPException(status_code=400, detail="channel must be phone, sip, or whatsapp")
    digits = "".join(ch for ch in (body.number or "") if ch.isdigit())
    if len(digits) < 6:
        raise HTTPException(status_code=400, detail="Please enter a valid phone number or channel ID")
    from datetime import datetime, timezone
    from backend.models.channel_number import ChannelNumber

    with get_session() as db:
        existing = (
            db.query(ChannelNumber)
            .filter(ChannelNumber.channel == channel, ChannelNumber.number == digits)
            .first()
        )
        if existing is not None:
            if existing.owner_id != user["id"]:
                raise HTTPException(status_code=409, detail="This number is already mapped to another account")
            existing.agent_id = body.agent_id
            db.commit()
            row = existing
        else:
            row = ChannelNumber(
                owner_id=user["id"],
                agent_id=body.agent_id,
                channel=channel,
                number=digits,
                created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
            db.add(row)
            db.commit()
        return {
            "id": row.id,
            "owner_id": row.owner_id,
            "agent_id": row.agent_id,
            "channel": row.channel,
            "number": row.number,
            "created_at": row.created_at,
        }


@runner_app.delete("/api/channel-numbers/{mapping_id}")
def api_delete_channel_number(mapping_id: int, authorization: str | None = Header(default=None)):
    """Remove a number-to-agent mapping owned by the signed-in user."""
    user = current_user(authorization)
    from backend.models.channel_number import ChannelNumber

    with get_session() as db:
        row = db.get(ChannelNumber, mapping_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Channel mapping not found")
        db.delete(row)
        db.commit()
    return {"ok": True}


@runner_app.get("/api/integrations/inbound/lookup")
def api_inbound_lookup(phone_number: str, authorization: str | None = Header(default=None)):
    """Resolve an active clinic's inbound integration by dialed phone number without restarting."""
    _check_sessions_key(authorization)
    from backend.services.integrations_service import find_inbound_by_phone

    match = find_inbound_by_phone(phone_number)
    if match is None:
        raise HTTPException(status_code=404, detail="No enabled inbound integration for this number")
    return {"found": True, **match}


@runner_app.get("/api/templates")
def api_list_templates(authorization: str | None = Header(default=None)):
    """Return all validated business-type templates (vocabularies, flows, enabled tools)."""
    current_user(authorization)
    from backend.services.template_service import list_templates

    return list_templates()


@runner_app.get("/api/packs")
def api_list_packs(authorization: str | None = Header(default=None)):
    """List all published domain packs and their available versions."""
    current_user(authorization)
    from backend.services.domain_pack import list_pack_versions, list_packs, load_pack

    out = []
    for pid in list_packs():
        versions = list_pack_versions(pid)
        latest = load_pack(pid, versions[-1])
        out.append({
            "pack_id": pid,
            "versions": versions,
            "latest_version": versions[-1],
            "display_name": latest.display_name,
            "has_bookings": latest.has_bookings,
            "tool_count": len(latest.enabled_tools),
            "slot_count": len(latest.slots),
            "guardrail_count": len(latest.guardrails),
        })
    return out


@runner_app.get("/api/packs/{pack_id}/diff")
def api_pack_diff(
    pack_id: str,
    from_version: int,
    to_version: int,
    authorization: str | None = Header(default=None),
):
    """Preview differences (slots, tools, guardrails, persona) between two pack versions."""
    current_user(authorization)
    from backend.services.domain_pack import pack_diff

    try:
        return pack_diff(pack_id, from_version, to_version)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


class _PackDraftBody(_BaseModel):
    pack_id: str
    display_name: str
    has_bookings: bool = False
    slots: list[dict] = []
    guardrails: list[str] = []
    persona: dict = {}
    enabled_tools: list[str] = []
    allowed_tenant_tools: list[str] | None = None


@runner_app.post("/api/packs/draft")
def api_draft_pack(body: _PackDraftBody, authorization: str | None = Header(default=None)):
    """Validate a guided custom pack draft before owner approval (never weakens platform rules)."""
    current_user(authorization)
    from backend.services.domain_pack import load_pack, validate_pack
    from backend.services.guardrails import sanitize_tenant_text

    base = load_pack("generic", 1).to_dict()
    safe_tools = list(body.enabled_tools or base["enabled_tools"])
    if body.allowed_tenant_tools is not None:
        allowed = set(body.allowed_tenant_tools)
        disallowed = [t for t in safe_tools if t not in allowed]
        if disallowed:
            raise HTTPException(
                status_code=400,
                detail=f"Draft includes tools not enabled by tenant: {', '.join(disallowed)}",
            )
    clean_guardrails = [
        {"id": f"{body.pack_id.strip().lower()}.g{i}", "text": sanitize_tenant_text(g, 300), "check": ""}
        for i, g in enumerate(body.guardrails or [], start=1)
        if sanitize_tenant_text(g, 300)
    ]
    raw = {
        **base,
        "pack_id": body.pack_id.strip().lower(),
        "version": 1,
        "display_name": body.display_name.strip(),
        "has_bookings": bool(body.has_bookings),
        "slots": body.slots or base["slots"],
        "enabled_tools": safe_tools,
        "guardrails": clean_guardrails or base["guardrails"],
        "persona": {**base["persona"], **(body.persona or {})},
    }
    try:
        validated = validate_pack(raw)
        return {"valid": True, "requires_owner_review": True, "pack": validated.to_dict()}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class _PersonaPreviewBody(_BaseModel):
    tone: str | None = None
    formality: str | None = None
    verbosity: str | None = None
    max_reply_chars: int | None = None
    pace: str | None = None
    confirm_style: str | None = None
    filler_set: str | None = None
    voice: str | None = None
    tts_speed: float | None = None
    greeting: str | None = None
    language_mix: str | None = None


@runner_app.post("/api/agents/{agent_id}/persona-preview")
def api_persona_preview(
    agent_id: int,
    body: _PersonaPreviewBody,
    authorization: str | None = Header(default=None),
):
    """Render an owned agent's greeting and 3 sample replies from persona settings."""
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    from backend.services.persona_service import render_persona_preview

    overrides = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        return render_persona_preview(
            agent["business_name"],
            agent["agent_name"],
            agent["business_type"],
            overrides,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.get("/api/audit-logs")
def api_list_audit_logs(limit: int = 50, authorization: str | None = Header(default=None)):
    """Return tenant-scoped configuration audit logs (no secrets or transcripts)."""
    user = current_user(authorization)
    from backend.services.audit_service import list_audit_events

    return list_audit_events(user["id"], limit=limit)


@runner_app.get("/api/callbacks")
def list_callbacks(authorization: str | None = Header(default=None)):
    """Pending and completed human callback requests for the signed-in user."""
    user = current_user(authorization)
    from backend.models.callback_request import CallbackRequest

    with get_session() as db:
        rows = (
            db.query(CallbackRequest)
            .filter(CallbackRequest.owner_id == user["id"])
            .order_by(CallbackRequest.id.desc())
            .limit(50)
            .all()
        )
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


# ---- Outbound Reminder Campaigns & Cron Jobs ----
class _CampaignBody(_BaseModel):
    agent_id: int
    name: str
    channel: str = "whatsapp"  # whatsapp | voice | both
    days_ahead: int = 1
    cron_time: str = "09:00"
    enabled: bool = True
    message_template: str = ""


class _CampaignUpdateBody(_BaseModel):
    name: str | None = None
    channel: str | None = None
    days_ahead: int | None = None
    cron_time: str | None = None
    enabled: bool | None = None
    message_template: str | None = None


def _campaign_dict(c) -> dict:
    return {
        "id": c.id,
        "owner_id": c.owner_id,
        "agent_id": c.agent_id,
        "name": c.name,
        "channel": c.channel,
        "days_ahead": c.days_ahead,
        "cron_time": c.cron_time,
        "enabled": c.enabled,
        "message_template": c.message_template or "",
        "last_run_at": c.last_run_at or "",
        "last_run_status": c.last_run_status or "",
        "last_run_count": c.last_run_count or 0,
        "created_at": c.created_at,
    }


@runner_app.get("/api/campaigns")
def api_list_campaigns(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.models.outbound_campaign import OutboundCampaign

    with get_session() as db:
        rows = (
            db.query(OutboundCampaign)
            .filter(OutboundCampaign.owner_id == user["id"])
            .order_by(OutboundCampaign.id.desc())
            .all()
        )
        return [_campaign_dict(r) for r in rows]


@runner_app.post("/api/campaigns")
def api_create_campaign(body: _CampaignBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    _owned_agent_or_404(user, body.agent_id)
    from datetime import datetime, timezone
    from backend.models.outbound_campaign import OutboundCampaign

    ch = (body.channel or "whatsapp").strip().lower()
    if ch not in ("whatsapp", "voice", "both"):
        raise HTTPException(status_code=400, detail="channel must be whatsapp, voice, or both")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    with get_session() as db:
        row = OutboundCampaign(
            owner_id=user["id"],
            agent_id=body.agent_id,
            name=name,
            channel=ch,
            days_ahead=max(0, min(30, int(body.days_ahead or 0))),
            cron_time=(body.cron_time or "09:00").strip()[:5],
            enabled=bool(body.enabled),
            message_template=(body.message_template or "").strip(),
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        db.add(row)
        db.commit()
        return _campaign_dict(row)


@runner_app.put("/api/campaigns/{campaign_id}")
def api_update_campaign(campaign_id: int, body: _CampaignUpdateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.models.outbound_campaign import OutboundCampaign

    with get_session() as db:
        row = db.get(OutboundCampaign, campaign_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Campaign not found")
        if body.name is not None and body.name.strip():
            row.name = body.name.strip()
        if body.channel is not None:
            ch = body.channel.strip().lower()
            if ch not in ("whatsapp", "voice", "both"):
                raise HTTPException(status_code=400, detail="channel must be whatsapp, voice, or both")
            row.channel = ch
        if body.days_ahead is not None:
            row.days_ahead = max(0, min(30, int(body.days_ahead)))
        if body.cron_time is not None:
            row.cron_time = body.cron_time.strip()[:5] or "09:00"
        if body.enabled is not None:
            row.enabled = bool(body.enabled)
        if body.message_template is not None:
            row.message_template = body.message_template.strip()
        db.commit()
        return _campaign_dict(row)


@runner_app.delete("/api/campaigns/{campaign_id}")
def api_delete_campaign(campaign_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.models.outbound_campaign import CampaignRunLog, OutboundCampaign

    with get_session() as db:
        row = db.get(OutboundCampaign, campaign_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Campaign not found")
        db.query(CampaignRunLog).filter(CampaignRunLog.campaign_id == row.id).delete()
        db.delete(row)
        db.commit()
    return {"deleted": True}


@runner_app.post("/api/campaigns/{campaign_id}/run")
def api_run_campaign_now(campaign_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.services.outbound_campaigns import run_campaign

    res = run_campaign(campaign_id, owner_id=user["id"])
    if res.get("error"):
        raise HTTPException(status_code=404, detail=res["error"])
    return res


@runner_app.get("/api/campaigns/{campaign_id}/logs")
def api_campaign_logs(campaign_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.models.outbound_campaign import CampaignRunLog, OutboundCampaign

    with get_session() as db:
        c = db.get(OutboundCampaign, campaign_id)
        if c is None or c.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Campaign not found")
        rows = (
            db.query(CampaignRunLog)
            .filter(CampaignRunLog.campaign_id == campaign_id, CampaignRunLog.owner_id == user["id"])
            .order_by(CampaignRunLog.id.desc())
            .limit(50)
            .all()
        )
        return [
            {
                "id": r.id,
                "booking_id": r.booking_id,
                "channel": r.channel,
                "recipient_phone": r.recipient_phone,
                "recipient_name": r.recipient_name,
                "status": r.status,
                "detail": r.detail,
                "created_at": r.created_at,
            }
            for r in rows
        ]


@runner_app.post("/api/campaigns/run-due")
def api_run_due_campaigns(authorization: str | None = Header(default=None)):
    """Cron webhook endpoint: executes all enabled campaigns due at the current IST hour."""
    _check_sessions_key(authorization)
    from backend.services.outbound_campaigns import run_due_campaigns

    return run_due_campaigns()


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
    user = current_user(authorization)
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
    use_builtin_db: bool = True
    persona: dict | None = None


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
            use_builtin_db=body.use_builtin_db,
            persona=body.persona,
            owner_id=user["id"] if user is not None else None,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.post("/api/agents/{agent_id}/activate")
def api_activate_agent(agent_id: int, authorization: str | None = Header(default=None)):
    """Set which agent profile is default for the signed-in user."""
    user = current_user(authorization)
    from backend.services.knowledge_service import activate_agent

    agent = activate_agent(agent_id, owner_id=user["id"])
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent profile not found")
    return agent


@runner_app.get("/api/agents/{agent_id}/knowledge")
def api_list_knowledge(agent_id: int, authorization: str | None = Header(default=None)):
    """List knowledge base entries for an owned agent profile."""
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.services.knowledge_service import list_knowledge_entries

    return list_knowledge_entries(agent_id)


@runner_app.post("/api/agents/{agent_id}/knowledge")
def api_add_knowledge(agent_id: int, body: _KnowledgeCreateBody, authorization: str | None = Header(default=None)):
    """Add a FAQ / pricing / policy / directions entry to an owned agent's knowledge base."""
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.services.knowledge_service import add_knowledge_entry

    try:
        return add_knowledge_entry(agent_id, title=body.title, content=body.content, category=body.category)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


# ---- Generic Business Data CRUD (resources, services, slots, catalog) ----
def _ensure_agent_business(db, owner_id: int, agent: dict):
    from backend.models.business import Business

    biz = (
        db.query(Business)
        .filter(Business.owner_id == owner_id, Business.agent_id == agent["id"])
        .first()
    )
    if biz is None:
        biz = Business(
            owner_id=owner_id,
            agent_id=agent["id"],
            name=agent.get("business_name") or "Business",
            business_type=agent.get("business_type") or "service_desk",
        )
        db.add(biz)
        db.commit()
        db.refresh(biz)
    return biz


class _ResourceCreateBody(_BaseModel):
    name: str
    resource_type: str = "staff"


class _ServiceCreateBody(_BaseModel):
    name: str
    duration_minutes: int = 30
    price: float = 0.0
    description: str = ""


class _SlotCreateBody(_BaseModel):
    resource_id: int
    date: str  # YYYY-MM-DD
    start_time: str  # HH:MM
    end_time: str  # HH:MM
    capacity: int = 1


class _CatalogCreateBody(_BaseModel):
    title: str
    item_type: str = "listing"
    locality: str = ""
    category: str = ""
    price: float = 0.0
    description: str = ""


@runner_app.get("/api/agents/{agent_id}/resources")
def api_list_resources(agent_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    from backend.models.business import Resource

    with get_session() as db:
        biz = _ensure_agent_business(db, user["id"], agent)
        rows = db.query(Resource).filter(Resource.owner_id == user["id"], Resource.business_id == biz.id).order_by(Resource.id.desc()).all()
        return [{"id": r.id, "name": r.name, "resource_type": r.resource_type or "staff"} for r in rows]


@runner_app.post("/api/agents/{agent_id}/resources")
def api_create_resource(agent_id: int, body: _ResourceCreateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    from backend.models.business import Resource

    with get_session() as db:
        biz = _ensure_agent_business(db, user["id"], agent)
        row = Resource(owner_id=user["id"], business_id=biz.id, name=name, resource_type=(body.resource_type or "staff").strip())
        db.add(row)
        db.commit()
        return {"id": row.id, "name": row.name, "resource_type": row.resource_type}


@runner_app.put("/api/agents/{agent_id}/resources/{resource_id}")
def api_update_resource(agent_id: int, resource_id: int, body: _ResourceCreateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.models.business import Resource

    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    with get_session() as db:
        row = db.get(Resource, resource_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Resource not found")
        row.name = name
        if body.resource_type:
            row.resource_type = body.resource_type.strip()
        db.commit()
        return {"id": row.id, "name": row.name, "resource_type": row.resource_type}


@runner_app.delete("/api/agents/{agent_id}/resources/{resource_id}")
def api_delete_resource(agent_id: int, resource_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.models.business import Resource

    with get_session() as db:
        row = db.get(Resource, resource_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Resource not found")
        db.delete(row)
        db.commit()
    return {"deleted": True}


class _ResourceLeaveBody(_BaseModel):
    start_date: str  # YYYY-MM-DD
    end_date: str = ""  # defaults to start_date


@runner_app.post("/api/agents/{agent_id}/resources/{resource_id}/leave")
def api_mark_resource_leave(
    agent_id: int,
    resource_id: int,
    body: _ResourceLeaveBody,
    authorization: str | None = Header(default=None),
):
    """Block all available slots for an owned resource across a date range."""
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from datetime import datetime as _dt
    from backend.models.business import Resource, Slot

    try:
        start = _dt.strptime(body.start_date.strip(), "%Y-%m-%d").date()
        end = _dt.strptime((body.end_date or body.start_date).strip(), "%Y-%m-%d").date()
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Use YYYY-MM-DD dates") from error
    if end < start:
        raise HTTPException(status_code=400, detail="end_date cannot be before start_date")

    with get_session() as db:
        res = db.get(Resource, resource_id)
        if res is None or res.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Resource not found")
        blocked = (
            db.query(Slot)
            .filter(
                Slot.owner_id == user["id"],
                Slot.resource_id == res.id,
                Slot.date >= start,
                Slot.date <= end,
                Slot.status == "available",
            )
            .update({Slot.status: "blocked"})
        )
        db.commit()
    return {"blocked_slots": blocked, "start_date": start.isoformat(), "end_date": end.isoformat()}


@runner_app.get("/api/agents/{agent_id}/services")
def api_list_services(agent_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    from backend.models.business import Service

    with get_session() as db:
        biz = _ensure_agent_business(db, user["id"], agent)
        rows = db.query(Service).filter(Service.owner_id == user["id"], Service.business_id == biz.id).order_by(Service.id.desc()).all()
        return [{"id": r.id, "name": r.name, "duration_minutes": r.duration_minutes, "price": r.price, "description": r.description or ""} for r in rows]


@runner_app.post("/api/agents/{agent_id}/services")
def api_create_service(agent_id: int, body: _ServiceCreateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    from backend.models.business import Service

    with get_session() as db:
        biz = _ensure_agent_business(db, user["id"], agent)
        row = Service(owner_id=user["id"], business_id=biz.id, name=name, duration_minutes=max(5, int(body.duration_minutes or 30)), price=float(body.price or 0.0), description=(body.description or "").strip())
        db.add(row)
        db.commit()
        return {"id": row.id, "name": row.name, "duration_minutes": row.duration_minutes, "price": row.price, "description": row.description}


@runner_app.put("/api/agents/{agent_id}/services/{service_id}")
def api_update_service(agent_id: int, service_id: int, body: _ServiceCreateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.models.business import Service

    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    with get_session() as db:
        row = db.get(Service, service_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Service not found")
        row.name = name
        row.duration_minutes = max(5, int(body.duration_minutes or 30))
        row.price = float(body.price or 0.0)
        if body.description is not None:
            row.description = body.description.strip()
        db.commit()
        return {"id": row.id, "name": row.name, "duration_minutes": row.duration_minutes, "price": row.price, "description": row.description}


@runner_app.delete("/api/agents/{agent_id}/services/{service_id}")
def api_delete_service(agent_id: int, service_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.models.business import Service

    with get_session() as db:
        row = db.get(Service, service_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Service not found")
        db.delete(row)
        db.commit()
    return {"deleted": True}


@runner_app.get("/api/agents/{agent_id}/slots")
def api_list_generic_slots(agent_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    from backend.models.business import Slot

    with get_session() as db:
        biz = _ensure_agent_business(db, user["id"], agent)
        rows = db.query(Slot).filter(Slot.owner_id == user["id"], Slot.business_id == biz.id).order_by(Slot.date.desc(), Slot.start_time.asc()).limit(100).all()
        return [
            {
                "id": r.id,
                "resource_id": r.resource_id,
                "date": r.date.isoformat(),
                "start_time": r.start_time.strftime("%H:%M"),
                "end_time": r.end_time.strftime("%H:%M"),
                "status": r.status,
                "capacity": r.capacity,
            }
            for r in rows
        ]


@runner_app.post("/api/agents/{agent_id}/slots")
def api_create_generic_slot(agent_id: int, body: _SlotCreateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    from datetime import datetime as _dt
    from backend.models.business import Resource, Slot

    try:
        slot_date = _dt.strptime(body.date.strip(), "%Y-%m-%d").date()
        start_t = _dt.strptime(body.start_time.strip(), "%H:%M").time()
        end_t = _dt.strptime(body.end_time.strip(), "%H:%M").time()
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Use YYYY-MM-DD for date and HH:MM for times") from error
    with get_session() as db:
        res = db.get(Resource, body.resource_id)
        if res is None or res.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Resource not found")
        biz = _ensure_agent_business(db, user["id"], agent)
        row = Slot(
            owner_id=user["id"],
            business_id=biz.id,
            resource_id=res.id,
            date=slot_date,
            start_time=start_t,
            end_time=end_t,
            status="available",
            capacity=max(1, int(body.capacity or 1)),
        )
        db.add(row)
        db.commit()
        return {
            "id": row.id,
            "resource_id": row.resource_id,
            "date": row.date.isoformat(),
            "start_time": row.start_time.strftime("%H:%M"),
            "end_time": row.end_time.strftime("%H:%M"),
            "status": row.status,
            "capacity": row.capacity,
        }


@runner_app.delete("/api/agents/{agent_id}/slots/{slot_id}")
def api_delete_generic_slot(agent_id: int, slot_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.models.business import Slot

    with get_session() as db:
        row = db.get(Slot, slot_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Slot not found")
        db.delete(row)
        db.commit()
    return {"deleted": True}


@runner_app.get("/api/agents/{agent_id}/catalog")
def api_list_catalog(agent_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    from backend.models.business import CatalogItem

    with get_session() as db:
        biz = _ensure_agent_business(db, user["id"], agent)
        rows = db.query(CatalogItem).filter(CatalogItem.owner_id == user["id"], CatalogItem.business_id == biz.id).order_by(CatalogItem.id.desc()).all()
        return [
            {
                "id": r.id,
                "title": r.title,
                "item_type": r.item_type,
                "locality": r.locality or "",
                "category": r.category or "",
                "price": r.price,
                "description": r.description or "",
            }
            for r in rows
        ]


@runner_app.post("/api/agents/{agent_id}/catalog")
def api_create_catalog_item(agent_id: int, body: _CatalogCreateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    from backend.models.business import CatalogItem

    with get_session() as db:
        biz = _ensure_agent_business(db, user["id"], agent)
        row = CatalogItem(
            owner_id=user["id"],
            business_id=biz.id,
            agent_id=agent["id"],
            title=title,
            item_type=(body.item_type or "listing").strip(),
            locality=(body.locality or "").strip(),
            category=(body.category or "").strip(),
            price=float(body.price or 0.0),
            description=(body.description or "").strip(),
        )
        db.add(row)
        db.commit()
        return {
            "id": row.id,
            "title": row.title,
            "item_type": row.item_type,
            "locality": row.locality,
            "category": row.category,
            "price": row.price,
            "description": row.description,
        }


@runner_app.put("/api/agents/{agent_id}/catalog/{item_id}")
def api_update_catalog_item(agent_id: int, item_id: int, body: _CatalogCreateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.models.business import CatalogItem

    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    with get_session() as db:
        row = db.get(CatalogItem, item_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Catalog item not found")
        row.title = title
        row.locality = (body.locality or "").strip()
        row.category = (body.category or "").strip()
        row.price = float(body.price or 0.0)
        row.description = (body.description or "").strip()
        if body.item_type:
            row.item_type = body.item_type.strip()
        db.commit()
        return {
            "id": row.id,
            "title": row.title,
            "item_type": row.item_type,
            "locality": row.locality,
            "category": row.category,
            "price": row.price,
            "description": row.description,
        }


@runner_app.delete("/api/agents/{agent_id}/catalog/{item_id}")
def api_delete_catalog_item(agent_id: int, item_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.models.business import CatalogItem

    with get_session() as db:
        row = db.get(CatalogItem, item_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Catalog item not found")
        db.delete(row)
        db.commit()
    return {"deleted": True}


class _AgentUpdateBody(_BaseModel):
    business_name: str | None = None
    agent_name: str | None = None
    business_type: str | None = None
    greeting_text: str | None = None
    custom_instructions: str | None = None
    voice: str | None = None
    use_builtin_db: bool | None = None
    persona: dict | None = None


class _KnowledgeUpdateBody(_BaseModel):
    title: str | None = None
    content: str | None = None
    category: str | None = None


@runner_app.patch("/api/agents/{agent_id}")
def api_update_agent(agent_id: int, body: _AgentUpdateBody, authorization: str | None = Header(default=None)):
    """Edit an owned agent profile's name, business, greeting, or instructions."""
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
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
            use_builtin_db=body.use_builtin_db,
            persona=body.persona,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Agent profile not found")
    return updated


@runner_app.patch("/api/knowledge/{entry_id}")
def api_update_knowledge(entry_id: int, body: _KnowledgeUpdateBody, authorization: str | None = Header(default=None)):
    """Edit an owned knowledge base entry."""
    user = current_user(authorization)
    _owned_knowledge_or_404(user, entry_id)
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
    """Delete an owned knowledge base entry."""
    user = current_user(authorization)
    _owned_knowledge_or_404(user, entry_id)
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
    risk_class: str = "write"
    enabled: bool = True


class _CustomToolUpdateBody(_BaseModel):
    name: str | None = None
    description: str | None = None
    url: str | None = None
    method: str | None = None
    headers: dict | None = None
    parameters: list[dict] | None = None
    timeout_seconds: int | None = None
    risk_class: str | None = None
    enabled: bool | None = None


class _CustomToolTestBody(_BaseModel):
    arguments: dict = {}


@runner_app.get("/api/mcp/tools")
async def api_list_mcp_tools(
    agent_id: int | None = None,
    authorization: str | None = Header(default=None),
):
    """List live tools for the selected agent's domain pack (or all if no agent_id passed)."""
    allowed_names: set[str] | None = None
    if agent_id is not None:
        user = current_user(authorization)
        agent = _owned_agent_or_404(user, agent_id)
        if agent.get("use_builtin_db") is False:
            allowed_names = set()
        else:
            from backend.services.domain_pack import load_pack

            pack_id = str(agent.get("domain_pack") or agent.get("business_type") or "service_desk").strip().lower()
            try:
                pack = load_pack(pack_id, int(agent.get("pack_version") or 1))
                aliases = {"list_available_slots": "list_generic_slots"}
                allowed_names = {aliases.get(n, n) for n in pack.enabled_tools}
            except FileNotFoundError:
                allowed_names = None
    else:
        _check_sessions_key(authorization)

    from backend.mcp_client.client import MCP_SERVER_URL, get_mcp_tools
    from backend.services.tool_registry import HIDDEN_TENANT_ARGS

    try:
        tools = await get_mcp_tools()
    except Exception as error:  # noqa: BLE001
        return {"connected": False, "server_url": MCP_SERVER_URL, "error": str(error), "tools": []}

    items = []
    for t in tools:
        if allowed_names is not None and t.name not in allowed_names:
            continue
        schema = getattr(t, "args_schema", None)
        props = []
        if schema is not None and hasattr(schema, "model_fields"):
            for fname, finfo in schema.model_fields.items():
                if fname in HIDDEN_TENANT_ARGS:
                    continue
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
    """List custom HTTP/webhook tools attached to an owned agent profile."""
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
    from backend.services.custom_tools_service import list_custom_tools

    return list_custom_tools(agent_id, redact=True)


@runner_app.post("/api/agents/{agent_id}/tools")
def api_create_custom_tool(agent_id: int, body: _CustomToolCreateBody, authorization: str | None = Header(default=None)):
    """Create a custom HTTP/webhook tool for an owned agent profile."""
    user = current_user(authorization)
    _owned_agent_or_404(user, agent_id)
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
            risk_class=body.risk_class,
            enabled=body.enabled,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.patch("/api/tools/{tool_id}")
def api_update_custom_tool(tool_id: int, body: _CustomToolUpdateBody, authorization: str | None = Header(default=None)):
    """Update or toggle an owned custom HTTP/webhook tool."""
    user = current_user(authorization)
    _owned_tool_or_404(user, tool_id)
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
            risk_class=body.risk_class,
            enabled=body.enabled,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Custom tool not found")
    return updated


@runner_app.delete("/api/tools/{tool_id}")
def api_delete_custom_tool(tool_id: int, authorization: str | None = Header(default=None)):
    """Delete an owned custom HTTP/webhook tool."""
    user = current_user(authorization)
    _owned_tool_or_404(user, tool_id)
    from backend.services.custom_tools_service import delete_custom_tool

    if not delete_custom_tool(tool_id):
        raise HTTPException(status_code=404, detail="Custom tool not found")
    return {"ok": True}


@runner_app.post("/api/tools/{tool_id}/test")
async def api_test_custom_tool(tool_id: int, body: _CustomToolTestBody, authorization: str | None = Header(default=None)):
    """Execute an owned custom HTTP/webhook tool immediately with sample arguments."""
    user = current_user(authorization)
    spec = _owned_tool_or_404(user, tool_id)
    from backend.services.custom_tools_service import execute_custom_tool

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
    user = current_user(authorization)
    from backend.services.dashboard_service import get_overview

    return get_overview(owner_id=user["id"])


@runner_app.get("/api/agents/{agent_id}/dashboard")
def api_agent_domain_dashboard(agent_id: int, authorization: str | None = Header(default=None)):
    """Domain-specific dashboard summary for any non-hospital (or generic) agent."""
    user = current_user(authorization)
    agent = _owned_agent_or_404(user, agent_id)
    from backend.models.business import Booking, CatalogItem, Contact, Resource, Service, Slot
    from backend.models.callback_request import CallbackRequest

    with get_session() as db:
        biz = _ensure_agent_business(db, user["id"], agent)
        resources = (
            db.query(Resource)
            .filter(Resource.owner_id == user["id"], Resource.business_id == biz.id)
            .order_by(Resource.name)
            .all()
        )
        services = (
            db.query(Service)
            .filter(Service.owner_id == user["id"], Service.business_id == biz.id)
            .order_by(Service.name)
            .all()
        )
        catalog = (
            db.query(CatalogItem)
            .filter(CatalogItem.owner_id == user["id"], CatalogItem.business_id == biz.id)
            .order_by(CatalogItem.id.desc())
            .all()
        )
        avail_slots = (
            db.query(Slot)
            .filter(Slot.owner_id == user["id"], Slot.business_id == biz.id, Slot.status == "available")
            .count()
        )
        res_name_map = {r.id: r.name for r in resources}
        res_slot_counts = {
            r.id: db.query(Slot)
            .filter(Slot.owner_id == user["id"], Slot.resource_id == r.id, Slot.status == "available")
            .count()
            for r in resources
        }
        bookings = (
            db.query(Booking)
            .filter(Booking.owner_id == user["id"], Booking.business_id == biz.id)
            .order_by(Booking.id.desc())
            .limit(20)
            .all()
        )
        contact_ids = {b.contact_id for b in bookings if b.contact_id}
        contact_map = (
            {
                c.id: c.name or c.phone_number
                for c in db.query(Contact).filter(Contact.id.in_(contact_ids), Contact.owner_id == user["id"]).all()
            }
            if contact_ids
            else {}
        )
        callbacks = (
            db.query(CallbackRequest)
            .filter(CallbackRequest.owner_id == user["id"], CallbackRequest.agent_id == agent["id"])
            .order_by(CallbackRequest.id.desc())
            .limit(20)
            .all()
        )
        return {
            "agent": {
                "id": agent["id"],
                "agent_name": agent["agent_name"],
                "business_name": agent["business_name"],
                "domain_pack": agent.get("domain_pack") or agent.get("business_type") or "generic",
            },
            "stats": {
                "resources": len(resources),
                "services": len(services),
                "available_slots": avail_slots,
                "catalog": len(catalog),
                "bookings": len(bookings),
                "callbacks": len(callbacks),
            },
            "resources": [
                {"id": r.id, "name": r.name, "resource_type": r.resource_type, "available_slots": res_slot_counts.get(r.id, 0)}
                for r in resources
            ],
            "services": [
                {"id": s.id, "name": s.name, "duration_minutes": s.duration_minutes, "price": s.price}
                for s in services
            ],
            "catalog": [
                {
                    "id": c.id,
                    "title": c.title,
                    "item_type": c.item_type,
                    "locality": c.locality or "",
                    "category": c.category or "",
                    "price": c.price,
                    "description": c.description or "",
                }
                for c in catalog
            ],
            "bookings": [
                {
                    "id": b.id,
                    "contact_name": contact_map.get(b.contact_id, "Caller"),
                    "resource_name": res_name_map.get(b.resource_id, ""),
                    "booking_date": b.booking_date.isoformat() if b.booking_date else "",
                    "status": b.status,
                }
                for b in bookings
            ],
            "callbacks": [
                {
                    "id": cb.id,
                    "name": cb.name,
                    "phone_number": cb.phone_number,
                    "reason": cb.reason,
                    "status": cb.status,
                }
                for cb in callbacks
            ],
        }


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
    user = current_user(authorization)
    from backend.services.dashboard_service import count_bookings, list_bookings

    safe_limit = max(1, min(limit, 200))
    safe_offset = max(0, offset)
    items = list_bookings(status=status, doctor_id=doctor_id, limit=safe_limit, offset=safe_offset, owner_id=user["id"])
    total = count_bookings(status=status, doctor_id=doctor_id, owner_id=user["id"])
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
    user = current_user(authorization)
    from backend.services.dashboard_service import cancel_booking

    result = cancel_booking(booking_id, owner_id=user["id"])
    if result is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    return result


@runner_app.patch("/api/callbacks/{callback_id}")
def api_update_callback(
    callback_id: int,
    body: _CallbackStatusBody,
    authorization: str | None = Header(default=None),
):
    user = current_user(authorization)
    from backend.services.dashboard_service import update_callback_status

    try:
        result = update_callback_status(callback_id, body.status, owner_id=user["id"])
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if result is None:
        raise HTTPException(status_code=404, detail="Callback request not found")
    return result


@runner_app.get("/api/doctors")
def api_list_doctors(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.services.dashboard_service import list_departments_and_doctors

    return list_departments_and_doctors(owner_id=user["id"])


@runner_app.post("/api/departments")
def api_create_department(body: _DepartmentBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.services.dashboard_service import create_department

    try:
        return create_department(body.name, owner_id=user["id"])
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.post("/api/doctors")
def api_create_doctor(body: _DoctorBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.services.dashboard_service import create_doctor

    try:
        return create_doctor(body.name, body.department_id, owner_id=user["id"])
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
    """Update an owned doctor's name or department."""
    user = current_user(authorization)
    from backend.services.dashboard_service import update_doctor

    try:
        updated = update_doctor(doctor_id, name=body.name, department_id=body.department_id, owner_id=user["id"])
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return updated


@runner_app.delete("/api/doctors/{doctor_id}")
def api_delete_doctor(doctor_id: int, authorization: str | None = Header(default=None)):
    """Delete an owned doctor (blocked if they have active scheduled appointments)."""
    user = current_user(authorization)
    from backend.services.dashboard_service import delete_doctor

    try:
        ok = delete_doctor(doctor_id, owner_id=user["id"])
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if not ok:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return {"ok": True}


@runner_app.post("/api/doctors/{doctor_id}/leaves")
def api_add_doctor_leave(doctor_id: int, body: _DoctorLeaveBody, authorization: str | None = Header(default=None)):
    """Mark an owned doctor as on leave for a date range."""
    user = current_user(authorization)
    from backend.services.dashboard_service import add_doctor_leave

    try:
        return add_doctor_leave(
            doctor_id,
            start_date=body.start_date,
            end_date=body.end_date,
            reason=body.reason,
            owner_id=user["id"],
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@runner_app.delete("/api/leaves/{leave_id}")
def api_delete_doctor_leave(leave_id: int, authorization: str | None = Header(default=None)):
    """Remove an owned doctor leave entry."""
    user = current_user(authorization)
    from backend.services.dashboard_service import delete_doctor_leave

    if not delete_doctor_leave(leave_id, owner_id=user["id"]):
        raise HTTPException(status_code=404, detail="Leave entry not found")
    return {"ok": True}


@runner_app.post("/api/doctors/{doctor_id}/slots")
def api_generate_slots(
    doctor_id: int,
    body: _SlotsBody,
    authorization: str | None = Header(default=None),
):
    user = current_user(authorization)
    from backend.services.dashboard_service import generate_slots_for_date

    try:
        return generate_slots_for_date(
            doctor_id=doctor_id,
            date_str=body.date,
            start_time=body.start_time,
            end_time=body.end_time,
            slot_minutes=body.slot_minutes,
            owner_id=user["id"],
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
    from backend.services.tenant_context import (
        context_from_agent,
        current_call_context,
        resolve_agent_by_number,
        resolve_agent_for_web,
    )

    body = getattr(runner_args, "body", None) or {}
    dialed_number = str(body.get("dialed_number") or body.get("to_number") or "").strip() if isinstance(body, dict) else ""
    req_agent_id = body.get("agent_id") if isinstance(body, dict) else None
    req_agent_token = str(body.get("agent_token") or "").strip() if isinstance(body, dict) else ""
    channel = "sip" if dialed_number else "web"

    if dialed_number:
        active_agent = resolve_agent_by_number("sip", dialed_number) or resolve_agent_by_number("phone", dialed_number)
        if active_agent is None:
            logger.warning("Unmapped inbound number received — refusing to route to another tenant's agent.")
    else:
        active_agent = resolve_agent_for_web(
            agent_id=int(req_agent_id) if req_agent_id not in (None, "") else None,
            agent_token=req_agent_token,
        )

    call_ctx = context_from_agent(active_agent, channel=channel)
    current_call_context.set(call_ctx)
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
        await session.start(caller["id"], owner_id=call_ctx.owner_id, agent_id=call_ctx.agent_id)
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
