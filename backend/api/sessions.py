"""Call session log & latency SLO endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Response

from backend.api.deps import current_user, owned_agent_or_404
from backend.db.connection import get_session
from backend.services.session_log_service import SessionLogService

router = APIRouter(tags=["sessions"])


@router.get("/api/sessions")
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
        owned_agent_or_404(user, agent_id)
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


@router.get("/api/sessions/slo")
def sessions_slo(
    limit: int = 10,
    agent_id: int | None = None,
    authorization: str | None = Header(default=None),
):
    """Per-turn-type (zero-LLM, LLM no-tool, LLM + tool) and per-model p50/p90/p95 SLOs."""
    user = current_user(authorization)
    if agent_id is not None:
        owned_agent_or_404(user, agent_id)
    with get_session() as db:
        return SessionLogService(db).get_slo_summary(
            limit_sessions=limit, owner_id=user["id"], agent_id=agent_id
        )


@router.get("/api/sessions/{session_id}")
def session_details(session_id: int, authorization: str | None = Header(default=None)):
    """One owned session with every response: conversation, tools, latency and cost."""
    user = current_user(authorization)
    with get_session() as db:
        details = SessionLogService(db).get_session(session_id, owner_id=user["id"])
    if details is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return details
