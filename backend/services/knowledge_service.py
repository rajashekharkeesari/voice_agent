"""CRUD and zero-cost keyword search for custom AgentProfiles and Knowledge Base entries.

The active agent profile is cached in memory for CACHE_TTL_SECONDS so live voice
turns add 0 ms DB overhead. Any create/activate/update clears the cache right away.
"""
import re
import time
from datetime import datetime, timezone

from backend.db.connection import get_session
from backend.models.agent_profile import AgentProfile, KnowledgeEntry

CACHE_TTL_SECONDS = 30
_STOP_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "in", "on", "at", "to", "for", "of",
    "and", "or", "my", "your", "our", "do", "does", "can", "you", "me", "i", "we",
    "what", "when", "where", "how", "who", "which", "have", "has", "about", "there",
}
_WORD_RE = re.compile(r"[a-z0-9\u0900-\u097f\u0c00-\u0c7f]+")

_active_cache: tuple[float, dict | None] | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def invalidate_agent_cache():
    global _active_cache
    _active_cache = None


def _agent_dict(row: AgentProfile) -> dict:
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "business_name": row.business_name,
        "agent_name": row.agent_name,
        "business_type": row.business_type or "hospital",
        "greeting_text": row.greeting_text or "",
        "custom_instructions": row.custom_instructions or "",
        "voice": row.voice or "Avinash",
        "is_active": bool(row.is_active),
        "created_at": row.created_at,
    }


def _entry_dict(row: KnowledgeEntry) -> dict:
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "title": row.title,
        "category": row.category or "faq",
        "content": row.content,
        "created_at": row.created_at,
    }


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall((text or "").lower()) if len(w) > 1 and w not in _STOP_WORDS}


def get_active_agent() -> dict | None:
    """Return the active AgentProfile dict (cached for 30 s), or None if none exists."""
    global _active_cache
    now = time.monotonic()
    if _active_cache is not None and now - _active_cache[0] < CACHE_TTL_SECONDS:
        return _active_cache[1]
    try:
        with get_session() as db:
            row = db.query(AgentProfile).filter(AgentProfile.is_active.is_(True)).order_by(AgentProfile.id.desc()).first()
            data = _agent_dict(row) if row is not None else None
    except Exception:  # noqa: BLE001 - fall back to env defaults if DB isn't ready
        return None
    _active_cache = (now, data)
    return data


def list_agents(owner_id: int | None = None) -> list[dict]:
    with get_session() as db:
        q = db.query(AgentProfile)
        if owner_id is not None:
            q = q.filter(AgentProfile.owner_id == owner_id)
        rows = q.order_by(AgentProfile.is_active.desc(), AgentProfile.id.desc()).all()
        return [_agent_dict(r) for r in rows]


def create_agent(
    *,
    business_name: str,
    agent_name: str,
    business_type: str = "hospital",
    greeting_text: str = "",
    custom_instructions: str = "",
    voice: str = "Avinash",
    activate: bool = True,
    owner_id: int | None = None,
) -> dict:
    business = (business_name or "").strip()
    name = (agent_name or "").strip()
    if not business or not name:
        raise ValueError("business_name and agent_name are required")
    greeting = (greeting_text or "").strip() or f"Hello, I'm {name} from {business}. How can I help you today?"

    with get_session() as db:
        if activate:
            db.query(AgentProfile).update({AgentProfile.is_active: False})
        row = AgentProfile(
            owner_id=owner_id,
            business_name=business,
            agent_name=name,
            business_type=(business_type or "hospital").strip().lower(),
            greeting_text=greeting,
            custom_instructions=(custom_instructions or "").strip(),
            voice=(voice or "Avinash").strip(),
            is_active=bool(activate),
            created_at=_now(),
        )
        db.add(row)
        db.commit()
        result = _agent_dict(row)
    invalidate_agent_cache()
    return result


def activate_agent(agent_id: int) -> dict | None:
    with get_session() as db:
        row = db.get(AgentProfile, agent_id)
        if row is None:
            return None
        db.query(AgentProfile).update({AgentProfile.is_active: False})
        row.is_active = True
        db.commit()
        result = _agent_dict(row)
    invalidate_agent_cache()
    return result


def update_agent(
    agent_id: int,
    *,
    business_name: str | None = None,
    agent_name: str | None = None,
    business_type: str | None = None,
    greeting_text: str | None = None,
    custom_instructions: str | None = None,
    voice: str | None = None,
) -> dict | None:
    with get_session() as db:
        row = db.get(AgentProfile, agent_id)
        if row is None:
            return None
        old_name = (row.agent_name or "").strip()
        old_business = (row.business_name or "").strip()

        if business_name is not None:
            clean = business_name.strip()
            if not clean:
                raise ValueError("business_name cannot be empty")
            row.business_name = clean
        if agent_name is not None:
            clean = agent_name.strip()
            if not clean:
                raise ValueError("agent_name cannot be empty")
            row.agent_name = clean
        if business_type is not None:
            row.business_type = (business_type or "hospital").strip().lower()
        if greeting_text is not None:
            row.greeting_text = greeting_text.strip()
        if custom_instructions is not None:
            row.custom_instructions = custom_instructions.strip()
        if voice is not None and voice.strip():
            row.voice = voice.strip()

        # Keep old agent name & business name in sync inside greeting and prompt.
        new_name = (row.agent_name or "").strip()
        new_business = (row.business_name or "").strip()
        if old_name and new_name and old_name.lower() != new_name.lower():
            pat = re.compile(rf"\b{re.escape(old_name)}\b", re.IGNORECASE)
            row.greeting_text = pat.sub(new_name, row.greeting_text or "")
            row.custom_instructions = pat.sub(new_name, row.custom_instructions or "")
        if old_business and new_business and old_business.lower() != new_business.lower():
            bpat = re.compile(re.escape(old_business), re.IGNORECASE)
            row.greeting_text = bpat.sub(new_business, row.greeting_text or "")
            row.custom_instructions = bpat.sub(new_business, row.custom_instructions or "")

        db.commit()
        result = _agent_dict(row)
    invalidate_agent_cache()
    return result


def add_knowledge_entry(agent_id: int, *, title: str, content: str, category: str = "faq") -> dict:
    clean_title = (title or "").strip()
    clean_content = (content or "").strip()
    if not clean_title or not clean_content:
        raise ValueError("title and content are required")
    with get_session() as db:
        if db.get(AgentProfile, agent_id) is None:
            raise LookupError("Agent profile not found")
        row = KnowledgeEntry(
            agent_id=agent_id,
            title=clean_title,
            category=(category or "faq").strip().lower(),
            content=clean_content,
            created_at=_now(),
        )
        db.add(row)
        db.commit()
        return _entry_dict(row)


def list_knowledge_entries(agent_id: int) -> list[dict]:
    with get_session() as db:
        rows = (
            db.query(KnowledgeEntry)
            .filter(KnowledgeEntry.agent_id == agent_id)
            .order_by(KnowledgeEntry.id.desc())
            .all()
        )
        return [_entry_dict(r) for r in rows]


def delete_knowledge_entry(entry_id: int) -> bool:
    with get_session() as db:
        row = db.get(KnowledgeEntry, entry_id)
        if row is None:
            return False
        db.delete(row)
        db.commit()
        return True


def update_knowledge_entry(
    entry_id: int,
    *,
    title: str | None = None,
    content: str | None = None,
    category: str | None = None,
) -> dict | None:
    with get_session() as db:
        row = db.get(KnowledgeEntry, entry_id)
        if row is None:
            return None
        if title is not None:
            clean = title.strip()
            if not clean:
                raise ValueError("title cannot be empty")
            row.title = clean
        if content is not None:
            clean = content.strip()
            if not clean:
                raise ValueError("content cannot be empty")
            row.content = clean
        if category is not None:
            row.category = (category or "faq").strip().lower()
        db.commit()
        return _entry_dict(row)


def format_knowledge_block(agent_id: int | None, max_entries: int = 8) -> str:
    """Compact knowledge-base text block for the active agent (used inside prompts)."""
    if not agent_id:
        return ""
    try:
        entries = list_knowledge_entries(agent_id)[:max_entries]
    except Exception:  # noqa: BLE001
        return ""
    if not entries:
        return ""
    lines = [f"- [{e['category']}] {e['title']}: {e['content']}" for e in entries]
    return "\n## Knowledge base (use these exact facts)\n" + "\n".join(lines) + "\n"


def search_knowledge(query: str, agent_id: int | None = None, limit: int = 3) -> list[dict]:
    """Keyword-overlap search across an agent's knowledge base entries."""
    if agent_id is None:
        active = get_active_agent()
        agent_id = active["id"] if active else None
    if not agent_id:
        return []
    q_tokens = _tokens(query)
    if not q_tokens:
        return []
    entries = list_knowledge_entries(agent_id)
    scored = []
    for entry in entries:
        e_tokens = _tokens(f"{entry['title']} {entry['category']} {entry['content']}")
        overlap = len(q_tokens & e_tokens)
        if overlap > 0:
            scored.append((overlap, entry))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [entry for _, entry in scored[:limit]]
