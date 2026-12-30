"""Zero-cost post-call analytics: outcome tag, 1-line summary, and sentiment.

Runs locally on the saved session turns when a call ends — adds 0 ms to the live
call and ₹0 LLM token cost.
"""

OUTCOME_PRIORITY = (
    ("book_appointment", "booked"),
    ("reschedule_appointment", "rescheduled"),
    ("cancel_appointment", "cancelled"),
    ("request_callback", "callback_requested"),
)

URGENT_WORDS = (
    "chest pain", "bleeding", "can't breathe", "cant breathe", "trouble breathing",
    "unconscious", "emergency", "heart attack", "stroke", "ambulance",
)
FRUSTRATED_WORDS = (
    "frustrated", "angry", "useless", "not working", "stupid", "wrong", "terrible",
    "worst", "talk to a human", "speak to a person", "real person", "complaint",
)
POSITIVE_WORDS = (
    "thank you", "thanks", "great", "awesome", "perfect", "helpful", "good job",
    "ధన్యవాదాలు", "धन्यवाद", "शुक्रिया",
)


def analyze_session(turns: list[dict]) -> dict:
    """Return {"outcome", "summary", "sentiment"} for a finished call's turns."""
    answers = [t for t in turns if t.get("kind") != "greeting"]
    caller_text = " ".join((t.get("user_text") or "") for t in answers).lower()

    # 1. Outcome: determined from successful action tool calls first.
    succeeded_tools = []
    for turn in answers:
        for tool in turn.get("tools") or []:
            if tool.get("ok"):
                succeeded_tools.append(tool.get("name"))

    outcome = ""
    for tool_name, label in OUTCOME_PRIORITY:
        if tool_name in succeeded_tools:
            outcome = label
            break

    if not outcome:
        if not answers or not caller_text.strip():
            outcome = "abandoned"
        else:
            outcome = "inquiry"

    # 2. Sentiment: urgent > frustrated > positive > neutral.
    if any(word in caller_text for word in URGENT_WORDS):
        sentiment = "urgent"
    elif any(word in caller_text for word in FRUSTRATED_WORDS):
        sentiment = "frustrated"
    elif any(word in caller_text for word in POSITIVE_WORDS):
        sentiment = "positive"
    else:
        sentiment = "neutral"

    # 3. 1-line summary.
    if outcome == "booked":
        summary = "Appointment booked."
    elif outcome == "rescheduled":
        summary = "Appointment rescheduled."
    elif outcome == "cancelled":
        summary = "Appointment cancelled."
    elif outcome == "callback_requested":
        summary = "Caller requested a human callback."
    elif outcome == "abandoned":
        summary = "Call ended before the caller spoke."
    else:
        first_q = next(((t.get("user_text") or "").strip() for t in answers if (t.get("user_text") or "").strip()), "")
        summary = f"Inquiry: {first_q[:100]}" if first_q else "General inquiry."

    return {"outcome": outcome, "summary": summary, "sentiment": sentiment}
