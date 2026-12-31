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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SessionLogService:
    def __init__(self, db):
        self.db = db

    def start_session(self, caller_id: str) -> int:
        session = VoiceSession(caller_id=caller_id, started_at=_now())
        self.db.add(session)
        self.db.commit()
        return session.id

    def add_turn(self, session_id: int, turn: dict):
        row = SessionTurn(session_id=session_id, **{name: turn.get(name) for name in TURN_FIELDS})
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

    def list_sessions(self, limit: int = 50, offset: int = 0) -> list[dict]:
        sessions = (
            self.db.query(VoiceSession)
            .order_by(VoiceSession.id.desc())
            .offset(max(0, offset))
            .limit(max(1, min(limit, 200)))
            .all()
        )
        return [self._session_dict(s) for s in sessions]

    def count_sessions(self) -> int:
        return self.db.query(VoiceSession).count()

    def get_session(self, session_id: int) -> dict | None:
        """The session with all its responses, oldest first."""
        session = self.db.get(VoiceSession, session_id)
        if session is None:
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
