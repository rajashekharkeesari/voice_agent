"""Multi-tenant outbound reminder campaign & cron endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from backend.api.deps import check_sessions_key, current_user, owned_agent_or_404
from backend.db.connection import get_session
from backend.models.outbound_campaign import CampaignRunLog, OutboundCampaign

router = APIRouter(tags=["campaigns"])


class _CampaignBody(BaseModel):
    agent_id: int
    name: str
    channel: str = "whatsapp"  # whatsapp | voice | both
    days_ahead: int = 1
    cron_time: str = "09:00"
    enabled: bool = True
    message_template: str = ""


class _CampaignUpdateBody(BaseModel):
    name: str | None = None
    channel: str | None = None
    days_ahead: int | None = None
    cron_time: str | None = None
    enabled: bool | None = None
    message_template: str | None = None


def _campaign_dict(c: OutboundCampaign) -> dict:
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


@router.get("/api/campaigns")
def api_list_campaigns(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    with get_session() as db:
        rows = (
            db.query(OutboundCampaign)
            .filter(OutboundCampaign.owner_id == user["id"])
            .order_by(OutboundCampaign.id.desc())
            .all()
        )
        return [_campaign_dict(r) for r in rows]


@router.post("/api/campaigns")
def api_create_campaign(body: _CampaignBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    owned_agent_or_404(user, body.agent_id)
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


@router.put("/api/campaigns/{campaign_id}")
def api_update_campaign(campaign_id: int, body: _CampaignUpdateBody, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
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


@router.delete("/api/campaigns/{campaign_id}")
def api_delete_campaign(campaign_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    with get_session() as db:
        row = db.get(OutboundCampaign, campaign_id)
        if row is None or row.owner_id != user["id"]:
            raise HTTPException(status_code=404, detail="Campaign not found")
        db.query(CampaignRunLog).filter(CampaignRunLog.campaign_id == row.id).delete()
        db.delete(row)
        db.commit()
    return {"deleted": True}


@router.post("/api/campaigns/{campaign_id}/run")
def api_run_campaign_now(campaign_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    from backend.services.outbound_campaigns import run_campaign

    res = run_campaign(campaign_id, owner_id=user["id"])
    if res.get("error"):
        raise HTTPException(status_code=404, detail=res["error"])
    return res


@router.get("/api/campaigns/{campaign_id}/logs")
def api_campaign_logs(campaign_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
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


@router.post("/api/campaigns/run-due")
def api_run_due_campaigns(authorization: str | None = Header(default=None)):
    """Cron webhook endpoint: executes all enabled campaigns due at the current IST hour."""
    check_sessions_key(authorization)
    from backend.services.outbound_campaigns import run_due_campaigns

    return run_due_campaigns()
