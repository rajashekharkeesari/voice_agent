"""Deterministic voice replies for common read-only lookup tools.

When a single lookup tool (list_available_slots, list_available_doctors, or
identify_patient) returns a clear result, we can speak the answer straight
away and skip the 2nd LLM round trip (~300-500 ms and ~3,500-6,000 tokens).
This keeps Groq TPM headroom free and avoids slow rate-limit fallbacks.
"""

from backend.agents.directory import doctor_name

LOOKUP_REPLY_TOOLS = ("list_available_slots", "list_available_doctors", "identify_patient")


def _join_list(items: list[str], language: str) -> str:
    items = [item for item in items if item]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    conj = {"hi-IN": "या", "te-IN": "లేదా"}.get(language, "or")
    if len(items) == 2:
        return f"{items[0]} {conj} {items[1]}"
    return f"{', '.join(items[:-1])}, {conj} {items[-1]}"


def _join_and(items: list[str], language: str) -> str:
    items = [item for item in items if item]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    conj = {"hi-IN": "और", "te-IN": "మరియు"}.get(language, "and")
    if len(items) == 2:
        return f"{items[0]} {conj} {items[1]}"
    return f"{', '.join(items[:-1])}, {conj} {items[-1]}"


def _short_time(slot: dict) -> str:
    raw = str(slot.get("time") or slot.get("start_time") or "").strip()
    return raw[:5] if len(raw) >= 5 and raw[2] == ":" else raw


def _slot_times(slots: list[dict], limit: int = 3) -> list[str]:
    return [t for t in (_short_time(s) for s in (slots or [])[:limit]) if t]


def _render_slots(data: dict, language: str, arguments: dict | None) -> str | None:
    if not data.get("success"):
        return None
    day = data.get("day") or data.get("date") or ""
    doc = doctor_name((arguments or {}).get("doctor_id")) if arguments else ""
    times = _slot_times(data.get("slots") or [])
    if times:
        joined = _join_list(times, language)
        if language == "hi-IN":
            who = f"{doc} के पास " if doc else ""
            return f"{who}{day} को {joined} बजे का समय खाली है। कौन सा समय चाहिए?"
        if language == "te-IN":
            who = f"{doc} గారికి " if doc else ""
            return f"{who}{day} రోజున {joined} గంటలకు సమయాలు ఖాళీగా ఉన్నాయి. ఏ సమయం కావాలి?"
        who = f"{doc} has" if doc else "There are"
        return f"{who} free times on {day} at {joined}. Which time would you like?"

    next_day = data.get("next_free_day") or data.get("next_free_date")
    next_times = _slot_times(data.get("next_free_slots") or [])
    if next_day and next_times:
        joined = _join_list(next_times, language)
        if language == "hi-IN":
            return f"{day} को कोई समय खाली नहीं है। अगला खाली दिन {next_day} है: {joined} बजे। कौन सा समय चाहिए?"
        if language == "te-IN":
            return f"{day} రోజున ఖాళీ సమయాలు లేవు. తర్వాత ఖాళీ రోజు {next_day}: {joined}. ఏ సమయం కావాలి?"
        return f"No free times on {day}. The next free day is {next_day} at {joined}. Which time works?"

    if language == "hi-IN":
        return f"{day} को कोई समय खाली नहीं है। क्या आप किसी और डॉक्टर को देखना चाहेंगे?"
    if language == "te-IN":
        return f"{day} రోజున ఖాళీ సమయాలు లేవు. మరో డాక్టర్‌ను చూడమంటారా?"
    return f"No free times are available on {day}. Would you like to check another doctor?"


def _render_doctors(data: dict, language: str) -> str | None:
    if not data.get("success"):
        return None
    day = data.get("day") or data.get("date") or ""
    doctors = [d.get("name") for d in (data.get("doctors") or [])[:5] if d.get("name")]
    if doctors:
        joined = _join_and(doctors, language)
        if language == "hi-IN":
            return f"{day} को {joined} उपलब्ध हैं। आप किस डॉक्टर से मिलना चाहेंगे?"
        if language == "te-IN":
            return f"{day} రోజున {joined} అందుబాటులో ఉన్నారు. ఏ డాక్టర్‌ను కలవాలి?"
        return f"On {day} we have {joined}. Which doctor would you like?"

    next_day = data.get("next_free_day") or data.get("next_free_date")
    if next_day:
        if language == "hi-IN":
            return f"{day} को कोई डॉक्टर उपलब्ध नहीं है। अगला उपलब्ध दिन {next_day} है। क्या मैं वह दिन देखूँ?"
        if language == "te-IN":
            return f"{day} రోజున ఏ డాక్టర్ అందుబాటులో లేరు. తర్వాత ఖాళీ రోజు {next_day}. ఆ రోజు చూడమంటారా?"
        return f"No doctors are free on {day}. The next free day is {next_day}. Would you like to check that day?"

    if language == "hi-IN":
        return f"{day} को कोई डॉक्टर उपलब्ध नहीं है। क्या आप कोई और तारीख देखना चाहेंगे?"
    if language == "te-IN":
        return f"{day} రోజున ఏ డాక్టర్ అందుబాటులో లేరు. మరో తేదీ చూడమంటారా?"
    return f"No doctors are free on {day}. Would you like to check another date?"


def _render_identify(data: dict, language: str) -> str | None:
    if data.get("found"):
        patient = data.get("patient") or {}
        name = str(patient.get("name") or "").strip()
        if language == "hi-IN":
            greet = f"नमस्ते {name} जी, " if name else "आपकी जानकारी मिल गई। "
            return f"{greet}आप किस विभाग या डॉक्टर से मिलना चाहेंगे?"
        if language == "te-IN":
            greet = f"నమస్కారం {name} గారు, " if name else "మీ వివరాలు దొరికాయి. "
            return f"{greet}ఏ విభాగం లేదా డాక్టర్‌ను కలవాలి?"
        greet = f"Welcome back, {name}. " if name else "I found your record. "
        return f"{greet}Which department or doctor would you like?"

    reason = data.get("reason")
    if reason == "no_phone_match":
        if language == "hi-IN":
            return "इस नंबर से कोई रिकॉर्ड नहीं मिला। क्या आप नए मरीज़ के रूप में रजिस्टर करना चाहेंगे?"
        if language == "te-IN":
            return "ఈ నంబర్‌తో ఎలాంటి రికార్డు దొరకలేదు. కొత్త పేషెంట్‌గా రిజిస్టర్ చేయమంటారా?"
        return "No record was found for that number. Would you like to register as a new patient?"
    if reason == "name_mismatch":
        if language == "hi-IN":
            return "यह नाम इस नंबर के रिकॉर्ड से मेल नहीं खाता। कृपया अपना पूरा नाम दोबारा बताइए।"
        if language == "te-IN":
            return "ఈ పేరు ఆ నంబర్ రికార్డుతో సరిపోలడం లేదు. దయచేసి మీ పూర్తి పేరు మళ్లీ చెప్పండి."
        return "That name does not match the phone number on file. Could you repeat your full name?"
    return None


def render_lookup_reply(
    tool_name: str,
    result: dict | None,
    language: str = "en-IN",
    arguments: dict | None = None,
) -> str | None:
    """Return a concise spoken reply for a lookup tool result, or None to let the LLM answer."""
    if not isinstance(result, dict):
        return None
    if result.get("needs_confirmation") or result.get("wait_for_caller"):
        return None
    if tool_name == "list_available_slots":
        return _render_slots(result, language, arguments)
    if tool_name == "list_available_doctors":
        return _render_doctors(result, language)
    if tool_name == "identify_patient":
        return _render_identify(result, language)
    return None
