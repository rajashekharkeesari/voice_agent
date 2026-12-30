"""Per-clinic configuration storage for Inbound, Outbound, and WhatsApp integrations."""
import json
import secrets
from datetime import datetime, timezone

from backend.db.connection import get_session
from backend.models.integration_config import IntegrationConfig

VALID_CHANNELS = {"inbound", "outbound", "whatsapp"}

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
        "phone_number_id": "",
        "business_account_id": "",
        "access_token": "",
        "verify_token": "",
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


def _is_configured(channel: str, config: dict) -> bool:
    return all(bool(str(config.get(f, "")).strip()) for f in _REQUIRED_FIELDS.get(channel, ()))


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
        return _format_row(ch, row)


def test_integration(owner_id: int | None, channel: str) -> dict:
    ch = (channel or "").strip().lower()
    if ch not in VALID_CHANNELS:
        raise ValueError("channel must be inbound, outbound, or whatsapp")
    all_cfg = get_all_integrations(owner_id)
    entry = all_cfg[ch]
    cfg = entry["config"]
    missing = [f for f in _REQUIRED_FIELDS.get(ch, ()) if not str(cfg.get(f, "")).strip()]
    if missing:
        labels = {
            "phone_number": "Phone Number / Channel ID",
            "provider": "Provider",
            "sender_id": "Sender Number / ID",
            "phone_number_id": "Phone Number ID",
            "business_account_id": "Business Account ID",
            "access_token": "Access Token",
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
