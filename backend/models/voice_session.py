from sqlalchemy import Column, Float, ForeignKey, Index, Integer, String, Text

from backend.db.connection import Base


class VoiceSession(Base):
    """One call: from clicking Start to clicking Stop, with its totals."""

    __tablename__ = "voice_sessions"
    __table_args__ = (
        Index("idx_voice_sessions_started_at", "started_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=True, index=True)
    caller_id = Column(String, default="")
    started_at = Column(String, nullable=False)  # ISO time, UTC
    ended_at = Column(String, default="")  # empty while the call is running
    seconds = Column(Float, default=0.0)
    turn_count = Column(Integer, default=0)

    llm_input_tokens = Column(Integer, default=0)
    llm_cached_tokens = Column(Integer, default=0)  # part of the input, read from the model's cache
    llm_output_tokens = Column(Integer, default=0)
    llm_rupees = Column(Float, default=0.0)
    tts_characters = Column(Integer, default=0)
    tts_rupees = Column(Float, default=0.0)
    stt_seconds_sent = Column(Float, default=0.0)
    stt_rupees = Column(Float, default=0.0)
    total_rupees = Column(Float, default=0.0)

    # Post-call analytics (zero LLM cost, computed when the call ends).
    outcome = Column(String, default="")  # booked | rescheduled | cancelled | callback_requested | inquiry | abandoned
    summary = Column(Text, default="")
    sentiment = Column(String, default="")  # positive | neutral | frustrated | urgent


class SessionTurn(Base):
    """One response of the bot: what the caller said, what the bot answered,
    which tools ran, how long it took and what it cost."""

    __tablename__ = "session_turns"
    __table_args__ = (
        Index("idx_session_turns_session_number", "session_id", "number"),
    )

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("voice_sessions.id"), nullable=False, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=True, index=True)
    number = Column(Integer, nullable=False)  # 0 is the greeting
    kind = Column(String, default="answer")  # "greeting" | "answer" | "interrupted"

    user_text = Column(Text, default="")
    language = Column(String, default="")
    filler = Column(Text, default="")  # e.g. "One moment, I'm looking up your record."
    reply = Column(Text, default="")

    # Latency in milliseconds. The chain of one response:
    #   caller stops speaking -> [stt_ms] -> transcript -> [turn_wait_ms] -> agent starts
    #   -> [llm_ms + tools_ms] -> first text (first_response_ms after the start)
    #   -> [tts_ms] -> first audio.  end_to_end_ms = caller stops speaking -> first audio.
    end_to_end_ms = Column(Integer)  # None when a step was not measured
    speech_start_to_audio_ms = Column(Integer)  # caller starts speaking -> first audio
    stt_ms = Column(Integer)
    turn_wait_ms = Column(Integer)
    prev_turn_wait_ms = Column(Integer)  # time spent waiting behind a previous interrupted turn
    classifier_ms = Column(Integer)  # decision classifier latency (nullable)
    classifier_tokens = Column(Integer)  # decision classifier tokens (nullable)
    fallback_reason = Column(String)  # timeout | 429 | connection | bad_response | ""
    first_response_ms = Column(Integer, default=0)  # agent start -> first words to the voice
    total_ms = Column(Integer, default=0)  # agent start -> full answer
    llm_ms = Column(Integer, default=0)  # time spent waiting for the model
    llm_ttft_ms = Column(Integer)  # first model request -> its first token
    tools_ms = Column(Integer, default=0)  # time spent in tools
    tts_ms = Column(Integer)  # first text -> first audio

    llm_requests = Column(Integer, default=0)
    llm_input_tokens = Column(Integer, default=0)
    llm_cached_tokens = Column(Integer, default=0)
    llm_output_tokens = Column(Integer, default=0)
    llm_rupees = Column(Float, default=0.0)
    tts_characters = Column(Integer, default=0)
    tts_rupees = Column(Float, default=0.0)
    stt_seconds = Column(Float, default=0.0)
    stt_characters = Column(Integer, default=0)  # length of the transcript
    stt_rupees = Column(Float, default=0.0)
    total_rupees = Column(Float, default=0.0)

    tools_json = Column(Text, default="[]")  # [{"name", "ms", "ok", "arguments"}]
    models_json = Column(Text, default="[]")  # [{"model", "requests", "input_tokens", ...}]
