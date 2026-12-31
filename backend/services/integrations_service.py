"""Per-clinic configuration storage for Inbound, Outbound, and WhatsApp integrations."""
import json
import secrets
import time
from datetime import datetime, timezone

from backend.db.connection import get_session
from backend.models.integration_config import IntegrationConfig

VALID_CHANNELS = {"inbound", "outbound", "whatsapp"}
_CACHE_TTL_SECONDS = 60.0
_live_cache: dict[tuple[str, int | None], tuple[float, dict | None]] = {}


def _invalidate_cache(channel: str | None = None) -> None:
    if channel is None:
        _live_cache.clear()
        return
    for key in [k for k in _live_cache if k[0] == channel]:
        _live_cache.pop(key, None)


def _digits_only(phone: str) -> str:
    return "".join(ch for ch in (phone or "") if ch.isdigit())

_DEFAULT_CONFIGS = {
    "inbound": {
        "phone_number": "",
        "verify_token": "",
    },
    "outbound": {
        "provider": "LiveKit SIP",
        "account_id": "",
        "api_key": "",
        "sender_id": "",
    },
    "whatsapp": {
        "provider": "meta",  # "meta" | "twilio"
        "phone_number_id": "",
        "business_account_id": "",
        "access_token": "",
        "verify_token": "",
        "twilio_account_sid": "",
        "twilio_auth_token": "",
        "twilio_from_number": "whatsapp:+14155238886",
    },
}

_REQUIRED_FIELDS = {
    "inbound": ("phone_number",),
    "outbound": ("provider", "sender_id"),
    "whatsapp": ("phone_number_id", "business_account_id", "access_token"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_config(raw: str, channel: str) -> dict:
    base = dict(_DEFAULT_CONFIGS.get(channel, {}))
    try:
        loaded = json.loads(raw or "{}")
        if isinstance(loaded, dict):
            base.update(loaded)
    except Exception:  # noqa: BLE001
        pass
    if channel in {"inbound", "whatsapp"} and not base.get("verify_token"):
        base["verify_token"] = secrets.token_urlsafe(16)
    return base


def _required_fields_for(channel: str, config: dict) -> tuple[str, ...]:
    if channel == "whatsapp" and str(config.get("provider") or "meta").strip().lower() == "twilio":
        return ("twilio_account_sid", "twilio_auth_token", "twilio_from_number")
    return _REQUIRED_FIELDS.get(channel, ())


def _is_configured(channel: str, config: dict) -> bool:
    return all(bool(str(config.get(f, "")).strip()) for f in _required_fields_for(channel, config))


def _format_row(channel: str, row: IntegrationConfig | None) -> dict:
    enabled = bool(row.enabled) if row is not None else False
    config = _parse_config(row.config_json if row else "{}", channel)
    return {
        "channel": channel,
        "enabled": enabled,
        "configured": _is_configured(channel, config),
        "config": config,
        "updated_at": row.updated_at if row else "",
    }


def get_all_integrations(owner_id: int | None = None) -> dict:
    with get_session() as db:
        q = db.query(IntegrationConfig)
        if owner_id is not None:
            q = q.filter(IntegrationConfig.owner_id == owner_id)
        else:
            q = q.filter(IntegrationConfig.owner_id.is_(None))
        rows = {r.channel: r for r in q.all()}
        return {ch: _format_row(ch, rows.get(ch)) for ch in ("inbound", "outbound", "whatsapp")}


def save_integration(
    owner_id: int | None,
    channel: str,
    *,
    enabled: bool,
    config: dict,
) -> dict:
    ch = (channel or "").strip().lower()
    if ch not in VALID_CHANNELS:
        raise ValueError("channel must be inbound, outbound, or whatsapp")

    with get_session() as db:
        q = db.query(IntegrationConfig).filter(IntegrationConfig.channel == ch)
        q = q.filter(IntegrationConfig.owner_id == owner_id) if owner_id is not None else q.filter(IntegrationConfig.owner_id.is_(None))
        row = q.first()

        merged = _parse_config(row.config_json if row else "{}", ch)
        allowed_keys = set(_DEFAULT_CONFIGS[ch].keys())
        for key, value in (config or {}).items():
            if key in allowed_keys:
                merged[key] = str(value or "").strip()

        if ch in {"inbound", "whatsapp"} and not merged.get("verify_token"):
            merged["verify_token"] = secrets.token_urlsafe(16)

        if row is None:
            row = IntegrationConfig(
                owner_id=owner_id,
                channel=ch,
                enabled=bool(enabled),
                config_json=json.dumps(merged),
                updated_at=_now(),
            )
            db.add(row)
        else:
            row.enabled = bool(enabled)
            row.config_json = json.dumps(merged)
            row.updated_at = _now()
        db.commit()
        _invalidate_cache(ch)
        return _format_row(ch, row)


def get_live_integration(channel: str, owner_id: int | None = None) -> dict | None:
    """Return enabled config dict for a channel from a 60s cache (invalidated immediately on save)."""
    ch = (channel or "").strip().lower()
    if ch not in VALID_CHANNELS:
        return None
    cache_key = (ch, owner_id)
    now = time.monotonic()
    cached = _live_cache.get(cache_key)
    if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1]
    with get_session() as db:
        q = db.query(IntegrationConfig).filter(
            IntegrationConfig.channel == ch,
            IntegrationConfig.enabled.is_(True),
        )
        if owner_id is not None:
            q = q.filter(IntegrationConfig.owner_id == owner_id)
        row = q.order_by(IntegrationConfig.id.desc()).first()
        result = _parse_config(row.config_json, ch) if row else None
        if result and not _is_configured(ch, result):
            result = None
    _live_cache[cache_key] = (now, result)
    return result


def find_inbound_by_phone(phone_number: str) -> dict | None:
    """Resolve an enabled inbound integration by dialed phone number (zero-restart webhook routing)."""
    target = _digits_only(phone_number)
    if not target:
        return None
    target_tail = target[-10:] if len(target) >= 10 else target
    with get_session() as db:
        rows = (
            db.query(IntegrationConfig)
            .filter(IntegrationConfig.channel == "inbound", IntegrationConfig.enabled.is_(True))
            .order_by(IntegrationConfig.id.desc())
            .all()
        )
        for row in rows:
            cfg = _parse_config(row.config_json, "inbound")
            stored = _digits_only(cfg.get("phone_number", ""))
            if stored and (stored == target or stored.endswith(target_tail) or target.endswith(stored)):
                return {"owner_id": row.owner_id, "config": cfg}
    return None


def test_integration(owner_id: int | None, channel: str) -> dict:
    ch = (channel or "").strip().lower()
    if ch not in VALID_CHANNELS:
        raise ValueError("channel must be inbound, outbound, or whatsapp")
    all_cfg = get_all_integrations(owner_id)
    entry = all_cfg[ch]
    cfg = entry["config"]
    missing = [f for f in _required_fields_for(ch, cfg) if not str(cfg.get(f, "")).strip()]
    if missing:
        labels = {
            "phone_number": "Phone Number / Channel ID",
            "provider": "Provider",
            "sender_id": "Sender Number / ID",
            "phone_number_id": "Phone Number ID",
            "business_account_id": "Business Account ID",
            "access_token": "Access Token",
            "twilio_account_sid": "Twilio Account SID",
            "twilio_auth_token": "Twilio Auth Token",
            "twilio_from_number": "Twilio WhatsApp From Number",
        }
        readable = ", ".join(labels.get(m, m) for m in missing)
        return {
            "ok": False,
            "status": "not_configured",
            "message": f"Please fill in: {readable}.",
        }
    return {
        "ok": True,
        "status": "connected",
        "message": f"{ch.title()} settings look complete and ready.",
    }
