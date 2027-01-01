"""Per-call tenant & agent context, signed public agent tokens, and number-to-agent lookup."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from contextvars import ContextVar
from dataclasses import dataclass

from backend.db.connection import get_session
from backend.models.agent_profile import AgentProfile
from backend.models.channel_number import ChannelNumber
from backend.services.auth_service import _secret_key


@dataclass(frozen=True)
class CallContext:
    """Resolved once before a call pipeline starts; injected server-side into every tool call."""

    owner_id: int | None
    agent_id: int | None
    business_type: str = "hospital"
    timezone: str = "Asia/Kolkata"
    default_language: str = "en-IN"
    voice: str = "Avinash"
    channel: str = "web"


current_call_context: ContextVar[CallContext | None] = ContextVar("current_call_context", default=None)


def _digits_only(number: str) -> str:
    return "".join(ch for ch in (number or "") if ch.isdigit())


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * ((4 - len(raw) % 4) % 4)
    return base64.urlsafe_b64decode(raw + padding)


def sign_agent_token(agent_id: int, owner_id: int, ttl_seconds: int = 86400 * 30) -> str:
    """Create a signed public token that resolves to exactly one (owner_id, agent_id)."""
    payload = {
        "aid": int(agent_id),
        "oid": int(owner_id),
        "exp": int(time.time()) + ttl_seconds,
    }
    encoded = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(_secret_key(), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64url(sig)}"


def verify_agent_token(token: str) -> tuple[int, int] | None:
    """Return (owner_id, agent_id) if valid and unexpired, else None."""
    try:
        encoded, sig_b64 = (token or "").split(".", 1)
        expected = hmac.new(_secret_key(), encoded.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64url(expected), sig_b64):
            return None
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return int(payload["oid"]), int(payload["aid"])
    except Exception:  # noqa: BLE001
        return None


def context_from_agent(agent: dict | None, *, channel: str = "web") -> CallContext:
    if not agent:
        return CallContext(owner_id=None, agent_id=None, channel=channel)
    return CallContext(
        owner_id=agent.get("owner_id"),
        agent_id=agent.get("id"),
        business_type=agent.get("business_type") or "hospital",
        voice=agent.get("voice") or "Avinash",
        channel=channel,
    )


def resolve_agent_by_number(channel: str, dialed_number: str) -> dict | None:
    """Look up an agent mapped to an inbound phone/SIP or WhatsApp number via channel_numbers."""
    ch = (channel or "").strip().lower()
    target = _digits_only(dialed_number)
    if not ch or not target:
        return None
    tail = target[-10:] if len(target) >= 10 else target
    with get_session() as db:
        rows = db.query(ChannelNumber).filter(ChannelNumber.channel == ch).all()
        for row in rows:
            stored = _digits_only(row.number)
            if stored and (stored == target or stored.endswith(tail) or target.endswith(stored)):
                agent = db.get(AgentProfile, row.agent_id)
                if agent is not None and agent.owner_id == row.owner_id:
                    return {
                        "id": agent.id,
                        "owner_id": agent.owner_id,
                        "business_name": agent.business_name,
                        "agent_name": agent.agent_name,
                        "business_type": agent.business_type or "hospital",
                        "greeting_text": agent.greeting_text or "",
                        "custom_instructions": agent.custom_instructions or "",
                        "voice": agent.voice or "Avinash",
                        "is_active": bool(agent.is_active),
                        "is_default": bool(agent.is_default),
                        "created_at": agent.created_at,
                    }
    return None


def resolve_agent_for_web(*, agent_id: int | None = None, agent_token: str = "", owner_id: int | None = None) -> dict | None:
    """Resolve exactly one agent for a web /start request."""
    from backend.services.knowledge_service import get_active_agent, get_agent, get_owned_agent

    if agent_token:
        verified = verify_agent_token(agent_token)
        if not verified:
            return None
        tok_owner, tok_agent = verified
        return get_owned_agent(tok_owner, tok_agent)
    if agent_id is not None:
        if owner_id is not None:
            return get_owned_agent(owner_id, int(agent_id))
        return get_agent(int(agent_id))
    if owner_id is not None:
        return get_active_agent(owner_id=owner_id)
    return get_active_agent()
