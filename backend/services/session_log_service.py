"""Saves and reads call sessions and their responses (for the Sessions view)."""

import json
from datetime import datetime, timezone

from backend.models.voice_session import SessionTurn, VoiceSession
from backend.services.call_analytics import analyze_session

# SessionTurn columns that come straight from a turn dict (see TurnRecord.to_dict).
TURN_FIELDS = (
    "number", "kind", "user_text", "language", "filler", "reply",
    "end_to_end_ms", "speech_start_to_audio_ms", "stt_ms", "turn_wait_ms", "prev_turn_wait_ms",
    "classifier_ms", "classifier_tokens", "fallback_reason", "first_response_ms", "total_ms",
    "llm_ms", "llm_ttft_ms", "tools_ms", "tts_ms",
    "llm_requests", "llm_input_tokens", "llm_cached_tokens", "llm_output_tokens", "llm_rupees",
    "tts_characters", "tts_rupees", "stt_seconds", "stt_characters", "stt_rupees", "total_rupees",
)

# Latencies averaged over a session's answers (greetings are not counted).
LATENCY_FIELDS = (
    "end_to_end_ms", "speech_start_to_audio_ms", "stt_ms", "turn_wait_ms",
    "llm_ms", "llm_ttft_ms", "tools_ms", "tts_ms", "total_ms",
)


def _percentile(values: list[int], p: int) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((p / 100) * (len(ordered) - 1)))
    return ordered[index]


def _bucket_stats(turns: list[dict], total_turns: int) -> dict:
    e2e = [t["end_to_end_ms"] for t in turns if t.get("end_to_end_ms") is not None]
    ttft = [t["llm_ttft_ms"] for t in turns if t.get("llm_ttft_ms") is not None]
    in_tok = sum(t.get("llm_input_tokens") or 0 for t in turns)
    cached_tok = sum(t.get("llm_cached_tokens") or 0 for t in turns)
    reqs = sum(t.get("llm_requests") or 0 for t in turns)
    n = len(turns)
    return {
        "turns": n,
        "share_pct": round(100 * n / total_turns, 1) if total_turns else 0.0,
        "avg_ms": round(sum(e2e) / len(e2e)) if e2e else None,
        "p50_ms": _percentile(e2e, 50),
        "p90_ms": _percentile(e2e, 90),
        "p95_ms": _percentile(e2e, 95),
        "ttft_p50_ms": _percentile(ttft, 50),
        "avg_in_tokens": round(in_tok / n) if n else 0,
        "cache_pct": round(100 * cached_tok / in_tok, 1) if in_tok else 0.0,
        "avg_requests": round(reqs / n, 2) if n else 0.0,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SessionLogService:
    def __init__(self, db):
        self.db = db

    def start_session(self, caller_id: str, owner_id: int | None = None, agent_id: int | None = None) -> int:
        session = VoiceSession(
            caller_id=caller_id,
            owner_id=owner_id,
            agent_id=agent_id,
            started_at=_now(),
        )
        self.db.add(session)
        self.db.commit()
        return session.id

    def add_turn(self, session_id: int, turn: dict, owner_id: int | None = None, agent_id: int | None = None):
        if owner_id is None or agent_id is None:
            parent = self.db.get(VoiceSession, session_id)
            if parent is not None:
                owner_id = parent.owner_id if owner_id is None else owner_id
                agent_id = parent.agent_id if agent_id is None else agent_id
        row = SessionTurn(
            session_id=session_id,
            owner_id=owner_id,
            agent_id=agent_id,
            **{name: turn.get(name) for name in TURN_FIELDS},
        )
        row.tools_json = json.dumps(turn["tools"], ensure_ascii=False)
        row.models_json = json.dumps(turn["models"], ensure_ascii=False)
        self.db.add(row)
        self.db.commit()

    def update_totals(self, session_id: int, summary: dict, turn_count: int, ended: bool = False):
        """Save the session totals (a SessionCost.summary())."""
        session = self.db.get(VoiceSession, session_id)
        if session is None:
            return
        session.seconds = summary["seconds"]
        session.turn_count = turn_count
        session.llm_input_tokens = summary["llm"]["input_tokens"]
        session.llm_cached_tokens = summary["llm"]["cached_tokens"]
        session.llm_output_tokens = summary["llm"]["output_tokens"]
        session.llm_rupees = summary["llm"]["rupees"]
        session.tts_characters = summary["tts"]["characters"]
        session.tts_rupees = summary["tts"]["rupees"]
        session.stt_seconds_sent = summary["stt"]["seconds_sent"]
        session.stt_rupees = summary["stt"]["rupees"]
        session.total_rupees = summary["total_rupees"]
        if ended:
            session.ended_at = _now()
            turns = (
                self.db.query(SessionTurn)
                .filter(SessionTurn.session_id == session_id)
                .order_by(SessionTurn.number)
                .all()
            )
            analytics = analyze_session([self._turn_dict(t) for t in turns])
            session.outcome = analytics["outcome"]
            session.summary = analytics["summary"]
            session.sentiment = analytics["sentiment"]
        self.db.commit()

    def list_sessions(
        self,
        limit: int = 50,
        offset: int = 0,
        owner_id: int | None = None,
        agent_id: int | None = None,
    ) -> list[dict]:
        q = self.db.query(VoiceSession)
        if owner_id is not None:
            q = q.filter(VoiceSession.owner_id == owner_id)
        if agent_id is not None:
            q = q.filter(VoiceSession.agent_id == agent_id)
        sessions = (
            q.order_by(VoiceSession.id.desc())
            .offset(max(0, offset))
            .limit(max(1, min(limit, 200)))
            .all()
        )
        return [self._session_dict(s) for s in sessions]

    def count_sessions(self, owner_id: int | None = None, agent_id: int | None = None) -> int:
        q = self.db.query(VoiceSession)
        if owner_id is not None:
            q = q.filter(VoiceSession.owner_id == owner_id)
        if agent_id is not None:
            q = q.filter(VoiceSession.agent_id == agent_id)
        return q.count()

    def get_session(self, session_id: int, owner_id: int | None = None) -> dict | None:
        """The session with all its responses, oldest first (scoped to owner_id when provided)."""
        session = self.db.get(VoiceSession, session_id)
        if session is None:
            return None
        if owner_id is not None and session.owner_id != owner_id:
            return None
        turns = (
            self.db.query(SessionTurn)
            .filter(SessionTurn.session_id == session_id)
            .order_by(SessionTurn.number)
            .all()
        )
        turn_dicts = [self._turn_dict(t) for t in turns]
        return {
            **self._session_dict(session),
            "llm_requests": sum(t["llm_requests"] or 0 for t in turn_dicts),
            "stt_characters": sum(t["stt_characters"] or 0 for t in turn_dicts),
            "average_latency_ms": self._average_latency(turn_dicts),
            "turns": turn_dicts,
        }

    def get_slo_summary(
        self,
        limit_sessions: int = 10,
        owner_id: int | None = None,
        agent_id: int | None = None,
    ) -> dict:
        """Per-turn-type and per-model latency/token SLOs across the latest sessions."""
        safe_limit = max(1, min(limit_sessions, 100))
        q = self.db.query(VoiceSession)
        if owner_id is not None:
            q = q.filter(VoiceSession.owner_id == owner_id)
        if agent_id is not None:
            q = q.filter(VoiceSession.agent_id == agent_id)
        sessions = q.order_by(VoiceSession.id.desc()).limit(safe_limit).all()
        session_ids = [s.id for s in sessions]
        if not session_ids:
            return {"sessions": 0, "turns": 0, "overall": _bucket_stats([], 0), "turn_types": {}, "models": {}}

        rows = (
            self.db.query(SessionTurn)
            .filter(SessionTurn.session_id.in_(session_ids), SessionTurn.kind == "answer")
            .all()
        )
        turns = [self._turn_dict(t) for t in rows]
        total = len(turns)
        by_type = {"zero_llm": [], "llm_no_tool": [], "llm_tool": []}
        by_model: dict[str, list[dict]] = {}
        for turn in turns:
            if not (turn.get("llm_requests") or 0):
                by_type["zero_llm"].append(turn)
            elif turn.get("tools"):
                by_type["llm_tool"].append(turn)
            else:
                by_type["llm_no_tool"].append(turn)

            models = [m.get("model") for m in (turn.get("models") or []) if m.get("model")]
            if len(models) == 1:
                by_model.setdefault(models[0], []).append(turn)
            elif len(models) > 1:
                by_model.setdefault("mixed", []).append(turn)

        return {
            "sessions": len(session_ids),
            "turns": total,
            "overall": _bucket_stats(turns, total),
            "turn_types": {name: _bucket_stats(bucket, total) for name, bucket in by_type.items()},
            "models": {name: _bucket_stats(bucket, total) for name, bucket in sorted(by_model.items())},
        }

    @staticmethod
    def _average_latency(turns: list[dict]) -> dict:
        """Average of each latency over the answers that measured it (None if none did)."""
        answers = [t for t in turns if t["kind"] != "greeting"]
        averages = {}
        for name in LATENCY_FIELDS:
            values = [t[name] for t in answers if t[name] is not None]
            averages[name] = round(sum(values) / len(values)) if values else None
        return averages

    @staticmethod
    def _session_dict(s: VoiceSession) -> dict:
        return {
            "id": s.id,
            "owner_id": s.owner_id,
            "agent_id": s.agent_id,
            "caller_id": s.caller_id,
            "started_at": s.started_at,
            "ended_at": s.ended_at,
            "seconds": s.seconds,
            "turn_count": s.turn_count,
            "llm": {
                "input_tokens": s.llm_input_tokens,
                "cached_tokens": s.llm_cached_tokens or 0,
                "output_tokens": s.llm_output_tokens,
                "rupees": s.llm_rupees,
            },
            "tts": {"characters": s.tts_characters, "rupees": s.tts_rupees},
            "stt": {"seconds_sent": s.stt_seconds_sent, "rupees": s.stt_rupees},
            "total_rupees": s.total_rupees,
            "outcome": s.outcome or "",
            "summary": s.summary or "",
            "sentiment": s.sentiment or "",
        }

    @staticmethod
    def _turn_dict(t: SessionTurn) -> dict:
        turn = {name: getattr(t, name) for name in TURN_FIELDS}
        turn["tools"] = json.loads(t.tools_json or "[]")
        turn["models"] = json.loads(t.models_json or "[]")
        return turn
