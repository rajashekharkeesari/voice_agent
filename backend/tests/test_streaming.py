"""The reply is streamed to text to speech one sentence at a time."""

import asyncio
import uuid

from backend.nodes.agent_runner import SentenceStreamer, chunk_text, token_sink


def stream(chunks, tool_names=()):
    sent = []
    streamer = SentenceStreamer(sent.append, list(tool_names))
    for chunk in chunks:
        streamer.add(chunk)
    return sent, streamer.finish()


def test_each_sentence_is_passed_on_as_soon_as_it_ends():
    sent = []
    streamer = SentenceStreamer(sent.append, [])
    streamer.add("We have Dr. Ar")
    streamer.add("jun Mehta in Cardiology. Which")
    assert sent == ["We have Dr. Arjun Mehta in Cardiology. "]  # the first sentence goes at once
    streamer.add(" one would you prefer?")
    assert streamer.finish() == "We have Dr. Arjun Mehta in Cardiology. Which one would you prefer?"
    assert sent[-1] == "Which one would you prefer? "


def test_times_and_titles_do_not_split_a_sentence():
    sent, reply = stream(["He is free at 9.30 and 10.00 tomorrow. ", "Shall I book Mr. ", "Rao in?"])
    assert sent == ["He is free at 9.30 and 10.00 tomorrow. ", "Shall I book Mr. Rao in? "]


def test_hindi_sentences_end_at_the_danda():
    sent, _ = stream(["डॉक्टर मेहता उपलब्ध हैं। ", "कौन सा समय चाहिए?"])
    assert sent == ["डॉक्टर मेहता उपलब्ध हैं। ", "कौन सा समय चाहिए? "]


def test_a_tool_name_in_the_text_is_never_spoken():
    sent, reply = stream(["/update_call_state So that's Doctor Nair. ", "Which day?"], ["update_call_state"])
    assert sent == ["So that's Doctor Nair. ", "Which day? "]
    assert "update_call_state" not in reply


def test_spaces_between_streamed_pieces_are_kept():
    # Gemini streams pieces like these; stripping them gave "We areopen".
    pieces = ["We are", " open Monday", " to Friday", " at night."]
    sent, reply = stream([chunk_text(piece) for piece in pieces])
    assert reply == "We are open Monday to Friday at night."
    assert chunk_text([{"type": "text", "text": " open"}]) == " open"  # content as blocks


def test_a_reply_without_a_full_stop_is_still_spoken():
    sent, reply = stream(["Okay"])
    assert sent == ["Okay "] and reply == "Okay"


def test_graph_yields_the_streamed_sentences_and_not_the_reply_again(monkeypatch):
    import backend.nodes.supervisor_node as supervisor_mod
    from backend.Graph.workflow import VoiceGraph

    async def fake_run_turn(prompt, state, thread_id="default", **kwargs):
        sink = token_sink.get()
        sink("We are open 8 to 8. ")
        sink("Anything else? ")
        return "We are open 8 to 8. Anything else?"

    async def supervisor_route(thread_id, state):
        return "supervisor"

    monkeypatch.setattr(supervisor_mod, "run_turn", fake_run_turn)
    monkeypatch.setattr(supervisor_mod, "choose_route", supervisor_route)

    graph = VoiceGraph()
    config = {"configurable": {"session_id": "stream-" + uuid.uuid4().hex[:6]}}

    async def run():
        return [piece async for piece in graph.astream({"input": "When are you open?"}, config=config)]

    assert asyncio.run(run()) == ["We are open 8 to 8. ", "Anything else? "]


def test_streamed_answers_of_the_openai_style_models_report_their_tokens(monkeypatch):
    """Evon streams without token counts unless asked, which left the cost panel at 0 for its answers."""
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    from backend.LLM import llm

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    for build in (llm._build_custom, llm._build_openai, llm._build_groq):
        model = build("some-model", 0.3)
        assert model.streaming is True and model.stream_usage is True


def test_groq_is_called_at_its_api_and_tried_once_when_there_is_a_fallback(monkeypatch):
    from backend.LLM import llm

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "gemini")
    monkeypatch.setenv("GROQ_REASONING_EFFORT", "low")
    model = llm._build_groq("openai/gpt-oss-120b", 0.3)
    assert str(model.openai_api_base) == "https://api.groq.com/openai/v1"
    assert model.max_retries == 0  # a 429 goes to Gemini at once
    assert model.max_tokens == 1024  # room for the reasoning and the reply
    assert model.extra_body == {"reasoning_effort": "low"}
    monkeypatch.delenv("GROQ_REASONING_EFFORT")
    assert llm._build_groq("some-model", 0.3).extra_body is None  # non-reasoning models refuse it


def test_gemini_as_the_fallback_never_gives_up_early(monkeypatch):
    """It is the last model: a 5 s cut-off would leave the turn without an answer."""
    from backend.LLM import llm

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "gemini")
    assert llm._build_gemini("gemini-3.5-flash-lite", 0.3, is_fallback=True).first_token_timeout is None
    assert llm._build_gemini("gemini-3.5-flash-lite", 0.3).first_token_timeout == 5.0


def test_gemini_waits_only_a_short_time_when_there_is_a_fallback(monkeypatch):
    from backend.LLM import llm

    monkeypatch.delenv("GEMINI_FIRST_TOKEN_SECONDS", raising=False)
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "custom")
    assert llm._gemini_limits() == {"first_token_timeout": 5.0, "max_retries": 1}  # then the fallback answers, no retries

    monkeypatch.setenv("GEMINI_FIRST_TOKEN_SECONDS", "0")  # switched off
    assert llm._gemini_limits() == {}

    monkeypatch.delenv("LLM_FALLBACK_PROVIDER")  # nobody to hand over to: keep Gemini's defaults
    monkeypatch.setenv("GEMINI_FIRST_TOKEN_SECONDS", "3")
    assert llm._gemini_limits() == {}


def test_the_directory_tells_the_model_not_to_say_doctor_ids():
    from backend.agents.directory import DIRECTORY_HEADER

    assert "doctor_id" in DIRECTORY_HEADER and "never say it aloud" in DIRECTORY_HEADER
