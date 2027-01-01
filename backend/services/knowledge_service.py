"""CRUD and zero-cost keyword search for custom AgentProfiles and Knowledge Base entries.

The active agent profile is cached in memory for CACHE_TTL_SECONDS so live voice
turns add 0 ms DB overhead. Any create/activate/update clears the cache right away.
"""
import json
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

MAX_CACHED_AGENTS = 256
MAX_CACHED_OWNERS = 128
_agent_cache: dict[int, tuple[float, dict | None]] = {}
_owner_default_cache: dict[int | None, tuple[float, dict | None]] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _evict_oldest(cache: dict, max_size: int) -> None:
    if len(cache) > max_size:
        oldest_key = min(cache, key=lambda k: cache[k][0])
        cache.pop(oldest_key, None)


def invalidate_agent_cache(agent_id: int | None = None, owner_id: int | None = None):
    try:
        from backend.services.agent_spec import invalidate_agent_spec
        from backend.services.guardrails import bump_agent_prompt_version
        from backend.services.kb_retrieval import invalidate_kb_index

        if agent_id is not None:
            bump_agent_prompt_version(int(agent_id))
            invalidate_agent_spec(int(agent_id))
            invalidate_kb_index(owner_id=owner_id, agent_id=int(agent_id))
        elif owner_id is not None:
            invalidate_kb_index(owner_id=owner_id)
    except Exception:  # noqa: BLE001
        pass
    if agent_id is None and owner_id is None:
        _agent_cache.clear()
        _owner_default_cache.clear()
        return
    if agent_id is not None:
        _agent_cache.pop(int(agent_id), None)
    # When an owner's default agent changes, clear that owner's cached agent entries too.
    if owner_id is not None or agent_id is not None:
        _owner_default_cache.pop(owner_id, None)
        for aid, (_, data) in list(_agent_cache.items()):
            if data and (
                (owner_id is not None and data.get("owner_id") == owner_id)
                or (agent_id is not None and data.get("id") == int(agent_id))
            ):
                _agent_cache.pop(aid, None)
    if agent_id is not None and owner_id is None:
        for oid, (_, data) in list(_owner_default_cache.items()):
            if data and data.get("id") == int(agent_id):
                _owner_default_cache.pop(oid, None)


def _agent_dict(row: AgentProfile) -> dict:
    try:
        persona = json.loads(getattr(row, "persona_json", None) or "{}")
        if not isinstance(persona, dict):
            persona = {}
    except (TypeError, ValueError):
        persona = {}
    try:
        pack_overrides = json.loads(getattr(row, "pack_overrides_json", None) or "{}")
        if not isinstance(pack_overrides, dict):
            pack_overrides = {}
    except (TypeError, ValueError):
        pack_overrides = {}
    btype = row.business_type or "hospital"
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "business_name": row.business_name,
        "agent_name": row.agent_name,
        "business_type": btype,
        "domain_pack": getattr(row, "domain_pack", None) or btype,
        "pack_version": int(getattr(row, "pack_version", None) or 1),
        "pack_overrides": pack_overrides,
        "greeting_text": row.greeting_text or "",
        "custom_instructions": row.custom_instructions or "",
        "voice": row.voice or "Avinash",
        "is_active": bool(row.is_active),
        "is_default": bool(getattr(row, "is_default", row.is_active)),
        "use_builtin_db": True if getattr(row, "use_builtin_db", None) is None else bool(row.use_builtin_db),
        "persona": persona,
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


def get_agent(agent_id: int) -> dict | None:
    """Return one AgentProfile dict by id (cached per agent_id for CACHE_TTL_SECONDS)."""
    aid = int(agent_id)
    now = time.monotonic()
    cached = _agent_cache.get(aid)
    if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]
    try:
        with get_session() as db:
            row = db.get(AgentProfile, aid)
            data = _agent_dict(row) if row is not None else None
    except Exception:  # noqa: BLE001
        return None
    _agent_cache[aid] = (now, data)
    _evict_oldest(_agent_cache, MAX_CACHED_AGENTS)
    return data


def get_owned_agent(owner_id: int, agent_id: int) -> dict | None:
    """Return the agent only if owned by owner_id; otherwise None (so callers return 404)."""
    data = get_agent(agent_id)
    if data is None or data.get("owner_id") != owner_id:
        return None
    return data


def get_owned_knowledge_entry(owner_id: int, entry_id: int) -> dict | None:
    """Return a knowledge entry only if its parent agent belongs to owner_id."""
    with get_session() as db:
        entry = db.get(KnowledgeEntry, int(entry_id))
        if entry is None:
            return None
        agent = db.get(AgentProfile, entry.agent_id)
        if agent is None or agent.owner_id != owner_id:
            return None
        return _entry_dict(entry)


def get_active_agent(owner_id: int | None = None, agent_id: int | None = None) -> dict | None:
    """Return the active/default AgentProfile for the current call or owner (cached per tenant)."""
    if agent_id is None and owner_id is None:
        from backend.services.tenant_context import current_call_context

        ctx = current_call_context.get()
        if ctx is not None:
            agent_id = ctx.agent_id
            owner_id = ctx.owner_id
    if agent_id is not None:
        data = get_agent(agent_id)
        if data is not None and (owner_id is None or data.get("owner_id") == owner_id):
            return data
        return None

    now = time.monotonic()
    cached = _owner_default_cache.get(owner_id)
    if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]
    try:
        with get_session() as db:
            q = db.query(AgentProfile)
            if owner_id is not None:
                q = q.filter(AgentProfile.owner_id == owner_id)
            row = (
                q.filter(AgentProfile.is_default.is_(True)).order_by(AgentProfile.id.desc()).first()
                or q.filter(AgentProfile.is_active.is_(True)).order_by(AgentProfile.id.desc()).first()
            )
            data = _agent_dict(row) if row is not None else None
    except Exception:  # noqa: BLE001 - fall back to env defaults if DB isn't ready
        return None
    _owner_default_cache[owner_id] = (now, data)
    _evict_oldest(_owner_default_cache, MAX_CACHED_OWNERS)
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
    use_builtin_db: bool = True,
    persona: dict | None = None,
    owner_id: int | None = None,
) -> dict:
    business = (business_name or "").strip()
    name = (agent_name or "").strip()
    if not business or not name:
        raise ValueError("business_name and agent_name are required")
    greeting = (greeting_text or "").strip() or f"Hello, I'm {name} from {business}. How can I help you today?"

    with get_session() as db:
        if activate:
            q = db.query(AgentProfile)
            if owner_id is not None:
                q = q.filter(AgentProfile.owner_id == owner_id)
            else:
                q = q.filter(AgentProfile.owner_id.is_(None))
            q.update({AgentProfile.is_active: False, AgentProfile.is_default: False})
        row = AgentProfile(
            owner_id=owner_id,
            business_name=business,
            agent_name=name,
            business_type=(business_type or "hospital").strip().lower(),
            greeting_text=greeting,
            custom_instructions=(custom_instructions or "").strip(),
            voice=(voice or "Avinash").strip(),
            is_active=bool(activate),
            is_default=bool(activate),
            use_builtin_db=bool(use_builtin_db),
            persona_json=json.dumps(persona) if isinstance(persona, dict) else "{}",
            created_at=_now(),
        )
        db.add(row)
        db.commit()
        result = _agent_dict(row)
    invalidate_agent_cache(agent_id=result["id"], owner_id=owner_id)
    return result


def activate_agent(agent_id: int, owner_id: int | None = None) -> dict | None:
    """Set an agent as default for its owner ONLY (never affects other owners)."""
    with get_session() as db:
        row = db.get(AgentProfile, agent_id)
        if row is None:
            return None
        if owner_id is not None and row.owner_id != owner_id:
            return None
        target_owner = row.owner_id
        q = db.query(AgentProfile)
        if target_owner is not None:
            q = q.filter(AgentProfile.owner_id == target_owner)
        else:
            q = q.filter(AgentProfile.owner_id.is_(None))
        q.update({AgentProfile.is_active: False, AgentProfile.is_default: False})
        row.is_active = True
        row.is_default = True
        db.commit()
        result = _agent_dict(row)
    invalidate_agent_cache(agent_id=result["id"], owner_id=target_owner)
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
    use_builtin_db: bool | None = None,
    persona: dict | None = None,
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
        if use_builtin_db is not None:
            row.use_builtin_db = bool(use_builtin_db)
        if persona is not None:
            if not isinstance(persona, dict):
                raise ValueError("persona must be an object")
            from backend.services.persona_service import get_persona

            validated = get_persona(row.business_type or "hospital", persona)
            row.persona_json = json.dumps(validated.to_dict())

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
    invalidate_agent_cache(agent_id=result["id"], owner_id=result.get("owner_id"))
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
