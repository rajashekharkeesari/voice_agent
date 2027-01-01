"""Audit logging helper for tenant config changes (never logs secrets or transcripts)."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.db.connection import get_session
from backend.models.audit_log import AuditLog


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log_audit_event(
    *,
    owner_id: int | None,
    actor_user_id: int | None,
    action: str,
    resource_type: str,
    resource_id: str | int = "",
    summary: str = "",
) -> None:
    """Best-effort audit log insert; never breaks the caller on error."""
    try:
        with get_session() as db:
            db.add(
                AuditLog(
                    owner_id=owner_id,
                    actor_user_id=actor_user_id,
                    action=(action or "").strip()[:80],
                    resource_type=(resource_type or "").strip()[:40],
                    resource_id=str(resource_id or "")[:64],
                    summary=(summary or "").strip()[:240],
                    created_at=_now(),
                )
            )
            db.commit()
    except Exception:  # noqa: BLE001
        pass


def list_audit_events(owner_id: int, limit: int = 50) -> list[dict]:
    safe_limit = max(1, min(limit, 200))
    with get_session() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.owner_id == owner_id)
            .order_by(AuditLog.id.desc())
            .limit(safe_limit)
            .all()
        )
        return [
            {
                "id": r.id,
                "action": r.action,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "summary": r.summary,
                "created_at": r.created_at,
            }
            for r in rows
        ]
