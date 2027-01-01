"""Shared auth & ownership dependencies for FastAPI API routers."""

from __future__ import annotations

import os
import secrets

from fastapi import HTTPException

SESSIONS_API_KEY = os.getenv("SESSIONS_API_KEY", "").strip()


def current_user(authorization: str | None) -> dict:
    from backend.services.auth_service import get_user_from_authorization

    user = get_user_from_authorization(authorization)
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in")
    return user


def check_sessions_key(authorization: str | None) -> None:
    if not SESSIONS_API_KEY:
        return
    if secrets.compare_digest(authorization or "", f"Bearer {SESSIONS_API_KEY}"):
        return
    from backend.services.auth_service import get_user_from_authorization

    if get_user_from_authorization(authorization) is not None:
        return
    raise HTTPException(status_code=401, detail="Please sign in or provide a valid sessions key")


def owned_agent_or_404(user: dict, agent_id: int) -> dict:
    from backend.services.knowledge_service import get_owned_agent

    agent = get_owned_agent(user["id"], agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent profile not found")
    return agent
