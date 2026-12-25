# Backend

The voice bot, the AI agent and the hospital tools.

## How a call works
1. The browser sends microphone audio to the voice bot (`pipecat/pipeline.py`).
2. Gnani speech-to-text turns it into a sentence.
3. The sentence goes into the LangGraph workflow (`Graph/workflow.py`).
4. The agent answers, calling hospital tools on the MCP server when it needs facts.
5. Gnani text-to-speech speaks the reply.

## The graph
Two nodes share one conversation:
- **supervisor** (`nodes/supervisor_node.py`): greets, identifies the patient, answers
  hospital and availability questions.
- **appointment** (`nodes/appointment_node.py`): books, reschedules and cancels.

`nodes/conditional_node.py` picks the node for each turn. A turn goes to the appointment
node when the caller mentions appointments, or while a booking flow is already running
(saved as `call_type` + `stage` in the call state). So "yes, confirm" stays in the flow.

`nodes/agent_runner.py` runs one agent turn: it gives the model the conversation history
and the node's tools. If the main model fails, it retries on the fallback model.

**Each node gets only the tools it needs** (`agents/prompts.py`): the supervisor gets
`PATIENT_TOOLS` + `list_available_slots` + `update_call_state`, the appointment node also
gets the booking tools. Every tool description is sent with every request, so fewer tools
means fewer input tokens. The agent always passes the current call's `thread_id`.

**The hospital directory is in the prompt** (`agents/directory.py`): departments, doctors
with their ids, opening hours and the next closures, about 640 characters, cached for
10 minutes. The model no longer calls a tool to find a doctor or the opening hours, and
each saved tool call is one model request less (about 1 s and 2,000+ input tokens).

**Fixed part and live part of the prompt.** `split_prompt` (`agents/prompts.py`) cuts each
prompt in two. The fixed part (rules and directory) is the system message and is the same
for every call of a node. The live part (reply language, date, call state) is sent as its
own message after it, marked as call details from the system.

**Gemini prefix cache** (`LLM/prompt_cache.py`). Each node's fixed part and its tool
descriptions are stored once in a Gemini cache (explicit context caching). Requests then
send only the live part and the conversation, and Gemini bills the cached tokens at a
tenth of the price ($0.03 instead of $0.30 per 1M tokens). Storage costs $1.00 per 1M
tokens per hour, so a cache lives 15 minutes (`GEMINI_CACHE_TTL_SECONDS`) and is extended
while calls use it. A cache is made in the background (first during `warm_up`), so no
answer waits for it, and a new one is made when the prompt or the directory changes.
It is only used when Gemini is the primary model; as the fallback, Gemini gets the full prompt.
- **Free tier:** Gemini has no context caching there and answers 404. The bot logs it
  once, sends full prompts, and tries again after 30 minutes. Implicit caching also needs
  a prompt of about 4,096 tokens, more than ours (about 2,200), so on the free tier no
  tokens are cached. The cost panel shows list prices; on the free tier nothing is charged.
- **Off:** set `GEMINI_PROMPT_CACHE=off`.
Cached tokens are counted from Gemini's answer (`cache_read`) and priced with
`CACHED_INPUT_PRICE_FRACTION` in `pipecat/session_cost.py`.

**Names in any script.** The caller may say their name in Telugu while it was saved in
Hindi or English letters. `services/name_match.py` compares the consonants of both names
(Telugu, Kannada, Tamil, Bengali etc. are mapped onto Hindi letters, then onto English
sounds), so "కేసరి రాజశేఖర్" finds "केसरी राजा शेखर". `identify_patient` uses it.

**Names in English letters.** The prompt tells the model to pass names to the tools in
English letters, and `PatientService` makes sure of it: `services/transliterate.py`
(`name_in_english_letters`) writes a Hindi, Telugu, Tamil, Kannada... name in English
letters before it is saved or searched ("కేసరి రాజశేఖర్" -> "Kesari Rajashekhar"). Older
rows saved in another script are still found.

**A name doesn't switch the language.** Speech to text tags a name by how it sounds, so an
English caller saying "Rajasekhar" came back as Telugu and the bot switched to Telugu.
`reply_language` (`pipecat/language_tracker.py`) keeps the current language when:
- the bot's last reply asked for the name and the answer is short (up to 4 words), or
- the answer is only 1-2 words and none of them is a common Hindi/Telugu word
  (`LANGUAGE_WORDS`: హాँ, नहीं, అవును, నమస్కారం...). So "मेहता" or "Cardiology" said in an
  English call keeps English, while "हाँ जी" switches to Hindi.
A full sentence in another language always switches. Short English words ("yes", "okay")
never switch a Hindi or Telugu call, because callers mix them in all the time.

**Phone numbers said aloud.** Speech to text may write "nine three nine two ...", "93925
23393", "+91 ..." or Hindi/Telugu number words. `services/phone_number.py`
(`normalize_phone`) turns all of these into 10 digits before a patient is searched or
saved ("double nine" works too). A number that isn't 10 digits is not searched: the tool
answers `reason="invalid_phone"` with the digits it heard, and the bot asks again.

**Dates are never in the past.** `services/hospital_clock.py` knows today in
`HOSPITAL_TIMEZONE`. The prompt lists the next 7 days and says which month a bare day
number means (today 19 Dec: "19-31 = December 2026; 1-18 = January 2027"). The tools
check it as well:
- `list_available_slots`, `book_appointment` and `reschedule_appointment` refuse a past
  date and tell the model the date the caller most likely meant (13 Dec -> 13 Jan).
- `list_available_slots` hides times that are already over today, and on a day without
  free times returns `next_free_date`, the times of that day (`next_free_slots`) and a
  `message`, so the bot offers a real day at once and doesn't guess another one.
- `list_available_doctors(date, department="")` lists the doctors with free times on a day
  (count and first times), for "which doctors are free?". With nobody free it returns
  `next_free_date`.
- Spoken text is cleaned (`clean_reply`): dates like 2026-12-26 become "Saturday the 26th",
  ids and `(4)` are removed, and 10-digit numbers are read digit by digit.
- Speech-to-text spellings of "yes" in Telugu/Hindi letters (`యా`, `ओके`...) count as yes when
  they are the whole answer (`YES_SOUNDS` in `confirmation.py`).
- `get_patient_appointments` lists only upcoming appointments that aren't cancelled.

**Booking occupies the slot.** `book_appointment` (`services/appointment_service.py`) writes
the appointment and sets the chosen slot to `booked`, so it no longer shows in
`list_available_slots`; cancelling frees it again. The slot must exist, belong to that
doctor, be on that date and be free (`slot_problem`), otherwise nothing is written and the
model is told why (`SLOT_MESSAGES`). Before, a slot id from another doctor or day was
accepted: the wrong slot was marked occupied while the appointment was written for a
different time. The appointment now stores the slot's own date and start time. If writing
the appointment fails, the slot is freed again. Rescheduling follows the same rules
(same doctor; without a date it moves to the day of the new slot), and cancelling an
already cancelled appointment no longer frees a slot somebody else has booked since.

## Folders
| Folder | What is in it |
| --- | --- |
| `pipecat/` | the voice bot (speech to text, graph, text to speech) |
| `Graph/` | the LangGraph workflow |
| `nodes/` | graph nodes, routing, agent runner |
| `agents/prompts.py` | the prompts of the two nodes |
| `states/` | the graph state |
| `LLM/llm.py` | creates the main and fallback chat models |
| `mcp_server/` | the hospital tools (FastMCP, port 8000) |
| `mcp_client/` | loads those tools for the agent |
| `services/` | business logic |
| `Repositories/` | database queries |
| `models/`, `db/` | tables, connection, sample data (`db/seed.py`), more slots (`db/add_slots.py`) |
| `tests/` | tests (they use an in-memory database) |

Data flows one way: tools -> services -> repositories -> models.

## Settings (`backend/.env`)
```
GNANI_API_KEY = ...                   # speech to text + text to speech

LLM_PROVIDER = groq                   # groq | gemini | custom | openai
LLM_MODEL = openai/gpt-oss-120b       # must support tool calling
GROQ_API_KEY = ...
GROQ_REASONING_EFFORT = low           # gpt-oss / qwen3 only: low is fastest

# Optional fallback, used when the main model fails (a 429, an outage)
LLM_FALLBACK_PROVIDER = gemini
LLM_FALLBACK_MODEL = gemini-3.5-flash-lite
GEMINI_API_KEY = ...

MCP_SERVER_URL = http://127.0.0.1:8000/mcp
sql_connection = sqlite:///./voice_agent.db
```
Other settings (all optional): `HOSPITAL_NAME`, `HOSPITAL_TIMEZONE`, `ASSISTANT_NAME`,
`GEMINI_THINKING_LEVEL`, `LLM_TEMPERATURE`.

## Languages (Telugu, Hindi, English)
The bot follows the language of the caller's latest sentence:
1. Speech to text (`prisma-v3.0`, `language="indic-auto"`) detects the language of every
   sentence. The likely languages are listed in `LIKELY_LANGUAGES` in `pipecat/pipeline.py`.
   Keep English first: with Telugu first, English came back in Telugu letters.
   `format="codemix"` keeps English words in English letters, so short English like
   "Yes, please" is not taken as Hindi.
2. `pipecat/language_tracker.py` remembers the detected language (for example `te-IN`).
3. The graph passes it to the prompt (`agents/prompts.py`), so the model replies in that
   language and script. Switching language mid-call works: the next reply follows.
4. Text to speech (`language="auto"`) speaks the language of the reply text. Every
   `timbre-v3.0` voice speaks all languages.

To add a language, add its code to `LIKELY_LANGUAGES` (2 to 4 codes) and make sure it is in
`LANGUAGE_NAMES` in `agents/prompts.py`.

## Cost
Gnani bills text to speech per character (Rs 18 per 10,000 characters) and speech to text per
hour of audio (Rs 20 per hour). The prompt (`agents/prompts.py`) keeps replies to about
100 characters, never more than 160.

**Cost per session in the UI.** One session runs from clicking Start to clicking Stop.
`pipecat/session_cost.py` counts LLM input and output tokens per model, text-to-speech
characters, speech-to-text seconds and the session time. The bot sends the totals to the
browser every second (an RTVI server message), and the panel under the top bar shows them.
When the call ends, the log has one line with the total. Prices are in `session_cost.py`
(`LLM_PRICES_USD`, `USD_TO_INR`, and the Gnani rates). They are list prices: on the Gemini
free tier and inside Gnani's free credits you are not actually charged.

**Speech to text only gets speech.** `GatedGnaniSTTService` (`pipecat/speech_gate.py`)
follows the pipeline's own voice detector and sends Gnani only the caller's speech, plus
0.6 s before it and 0.7 s of silence after it (`TAIL_SECS`; Gnani needs that silence to end
the sentence, 0.3 s was too short). The voice detector waits `VAD_STOP_SECS` = 0.5 s of
silence (`pipecat/pipeline.py`) before the caller counts as finished; pipecat's default is
0.2 s. The tail starts when the detector reports the end, so Gnani gets about 1.2 s of
silence either way. Measured with real audio (2 runs each, 3 sentences), end-to-end was
2.0 s (0.2 s / 1.0 s tail), 1.9 s (0.5 s / 0.7 s) and 1.9 s (0.2 s / 0.7 s): the same within
run-to-run noise. 0.5 s is kept because it cuts a caller off less when they pause.
The gate is closed from the start of the call, so
the silence while the greeting plays is not sent. Only if the voice detector reports
nothing for 30 s (`NO_VOICE_DETECTOR_SECONDS`) does it send all audio. Gnani
closes a session after 60 s without speech either way, so sending silence did not help. The
log shows the saving: `speech-to-text: sent 9.5s of 21.8s audio so far (56% saved)`.

The same class fixes two Gnani plugin settings: it marks transcripts as final (so the turn
continues as soon as the transcript arrives) and tells pipecat Gnani can take up to 2.5 s
(`GNANI_TTFS_P99`), so a slow transcript is not treated as "the caller said nothing".

## Gemini rate limit
The Gemini free tier allows 15 requests per minute, and a booking turn can need 2 or 3
(each tool call is one more request). Three things keep calls working:
- **Fewer requests.** `nodes/auto_save.py` saves details straight from tool results (the
  patient after `identify_patient`, the doctor, the date, and the result of a booking), so the
  model no longer spends a request on `update_call_state` for them.
- **Fallback per request.** If one Gemini request fails, only that request goes to the
  fallback model. Tools that already ran (like a booking) are not run again.
- **No requests that would fail.** `LLM/rate_limit.py` counts Gemini requests. At
  `LLM_REQUESTS_PER_MINUTE` (default 15), or after Gemini returns 429, turns go straight
  to the fallback until Gemini is available again. Set it to 0 with a paid key.

## Primary model and fallback
Groq is the primary model and Gemini the fallback. If a Groq request fails (an error, or a
429 rate limit), only that request is answered by Gemini; after a 429 every turn goes to
Gemini for the wait time Groq asked for. Groq is tried once (no retries) so the fallback
answers at once. As the fallback, Gemini has no first-token limit: nothing is behind it.

## Slow Gemini answers (when Gemini is the primary model)
Gemini's time to the first token varies: usually 1-2 s, sometimes 4-10 s (measured on the
same prompt with tools). With a fallback model configured, `GeminiWithFirstTokenLimit`
(`LLM/gemini_model.py`) drops a request that has produced no text or tool call after
`GEMINI_FIRST_TOKEN_SECONDS` (default 5) and the fallback answers that request.
In a 10-call test the slowest start fell from 7.6 s to about 3.5 s.
- The limit is applied on our side. The Gemini API refuses a request deadline under 10 s
  (400 "Manually set deadline is too short"), and the fallback then answered everything.
- Gemini's built-in retries (default 6, with waits) are off: `GEMINI_MAX_RETRIES=1`.
- Once the answer has started it is never cut off.
- `GEMINI_FIRST_TOKEN_SECONDS=0` turns the limit off. Without a fallback model it is off.
- OpenAI-compatible models (Groq) stream their token counts only when asked
  (`stream_usage=True`), so their answers show up in the cost panel.
- A paid Gemini key is the real fix for slow starts.

## Cached greeting
The greeting is a fixed line (`GREETING_TEXT` in `pipecat/greeting.py`). Gnani speaks it
once and the audio is saved in `pipecat/cache/`. On every call the bot plays that file and
sends the text to the chat as soon as the browser is ready: no model request, no
text-to-speech charge, no wait. Change the text or the voice and a new file is made
automatically. While it plays, the bot loads the tools (`warm_up`), so the first answer
is fast (1.7 s instead of 14.5 s in a test).

## Streaming the answer to text to speech
The answer is streamed: `run_turn` (`nodes/agent_runner.py`) reads the model's reply as it
is written (`agent.astream`, `stream_mode="messages"`) and `SentenceStreamer` passes it on
one sentence at a time through `token_sink`. `VoiceGraph.astream` yields each sentence to
pipecat, so text to speech starts on the first sentence while the model writes the rest.
- Each sentence is cleaned (`clean_reply`) before it is spoken, so a tool name the model
  wrote into its text is never read out. Tool calls and tool results are not spoken.
- A sentence ends at `.`, `!`, `?` or `।` followed by a space, but not after "Dr.", "Mr."...
- Streamed pieces keep their spaces (`chunk_text`); `message_text` strips them, which glued
  words together ("We areopen").
- Our replies are short (about 100 characters, often one sentence), so the gain is small
  for most answers; it grows with longer, multi-sentence replies.

## The record of the call lives in `HospitalState`
`states/hospital_state.py` holds, besides the conversation, the record of the call: patient
(`patient_id`, `patient_name`, `patient_phone_number`, `existing_patient`), `reason_for_call`,
`call_type`, `stage`, the appointment being worked on (`doctor_id`, `doctor_name`,
`preferred_date`, `preferred_time`, `slot_id`, `appointment_id`), `upcoming_appointments` (the
patient's own, with ids), `offered` (the free times just shown, with slot ids),
`booking_status` (the last booking, move or cancellation, e.g. "booked: Dr. Priya Nair on
2026-12-24 09:00 (appointment_id 17)") and `language`. The LangGraph checkpointer carries it
from turn to turn, in memory.
- **The nodes read it from `state`** (no database read per turn) and the prompt shows it as
  "Already recorded for this call". The model has **no tool to write it** (`update_call_state`
  was taken away; it used up one model request on 1 answer in 6).
- **The code writes it.** `nodes/call_details.py`: every place that learns something calls
  `record()`: routing (`route_for` in `conditional_node.py`: language, the first real request as
  the reason, call type and stage, "never mind" ends a request) and the tool wrappers
  (`auto_save.py`: patient, doctor, offered times, booking result). `record()` hands the detail
  to the node that is running, which returns it as a state update. It is memory only.
- **The database is written rarely**, not on every update (`call_states` table): right after a
  booking, move or cancellation goes through (`persist`), and once with the whole record when
  the call ends (`VoiceGraph.save_record`, called when the browser disconnects). A call that ends
  badly keeps its bookings but may lose the rest of its record. The voice bot never reads that
  copy back; it is for the MCP tools and for looking at a call.
- **Memory, not Redis.** One voice-bot process keeps the state of all its calls in memory
  already. Redis (or a database checkpointer) would only be needed to run several bot servers or
  to resume a call after a restart; then only the checkpointer in `Graph/workflow.py` changes.
- **The patient's appointments are loaded by the code** (`nodes/patient_context.py`): as soon as
  `identify_patient` finds the caller (name checked) or `register_patient` succeeds, and again
  after every booking, move or cancellation. The model has no `get_patient_appointments` tool
  any more (24 calls in the recorded sessions, 11 of them repeats). A phone number alone loads
  nothing: the appointments are private.
- **Actions only for the identified caller** (`Confirmations._check_owner`): a booking needs the
  patient_id of the record, a move or cancellation needs an `appointment_id` from that
  patient's `upcoming_appointments`. The model once invented appointment numbers after saying
  "I see you have an upcoming appointment" without looking anyone up. A patient search is
  refused when the name was never said by the caller (`name_was_said`, compared by sound, so
  Telugu or Hindi letters match the English spelling).
- **Repeat lookups** (same doctor and day, same patient) are answered from `nodes/tool_memory.py`
  for 120 s, with no server call and no spoken filler. A booking, move, cancellation or
  registration clears it.
- If a turn is cut off (the caller interrupts), the details that turn learned are lost from the
  graph state (a booking is already in the database).

## Confirmations: read back the number, ask before booking
The prompt tells the model to read the phone number back digit by digit ("9 3 9 2 ...
Is that right?") and to ask "Shall I book it?" before booking, moving or cancelling. A model
does not always do it (it once booked and cancelled on the first mention), so the tools check
it too (`nodes/confirmation.py`, used by `_with_auto_save` in `nodes/agent_runner.py`). A tool
that is refused does nothing, says no filler line, and tells the model to ask first.
A phone number that is not 10 digits is refused the same way (`PHONE_WRONG_LENGTH`): no
search, no read-back, and the model is told to say how many digits it heard. The prompt asks
for the name and the phone number in one question.
A phone number that is not 10 digits is refused the same way (`PHONE_WRONG_LENGTH`): no
search, no read-back, and the model is told to say how many digits it heard. The prompt asks
for the name and the phone number in one question.
- **Phone tools** (`identify_patient`, `find_patient_by_phone`, `register_patient`) run only
  for a number the bot has read back and the caller has confirmed with a yes. A yes to a
  read-back confirms the number for the rest of the call, even on a turn where the model
  calls no tool.
- **`book_appointment`, `reschedule_appointment`, `cancel_appointment`** run only when the
  bot's last message was a question and the caller answered yes. A time the caller picks is
  not a yes.
- **A doctor's name is not accepted as the patient's name** (the model once searched with the
  doctor named in the first sentence).
- Yes and no words are in `YES_WORDS` / `NO_WORDS` (English, Hindi, Telugu). Words that also
  appear in ordinary requests ("please", "right") are left out on purpose.
- **Ids across the confirmation turn.** The model does not see tool results of earlier turns,
  and a confirmation turn now sits between "which time?" and the booking. So `auto_save`
  stores what was just offered in the call state (`offered`: "free times of doctor_id 1 on
  2026-12-24: 09:00 = slot_id 366, ..." or "appointment_id 12 = Dr. Priya Nair on ...") and the
  prompt shows it as "options just shown". Without it the model guessed `slot_id: 1`.
- The prompt has no example names or numbers: the model copied "Kesari", "Ravi Kumar" and an
  example phone number from it, and searched for them before the caller said anything.
- **Cancel it / book it count as a yes** only after the bot asked to confirm something
  (`asked_to_confirm`: "Shall I...", "Do you want me to...", "Is that right?"). After "Which
  appointment?" the same words are a request, not a confirmation. A reply in Hindi or Telugu
  is accepted as any question.
- **No false "done".** Replies are spoken sentence by sentence, so each sentence is checked
  first (`holds_claim`). "Has been cancelled", "I've booked it" and the Hindi and Telugu
  equivalents are held back on any turn where no booking, move or cancel tool ran. Looser
  wording ("is confirmed") is held only on the turn where the caller just said yes, because
  it can also be a correct description of an existing appointment. After one held sentence
  the rest of that reply is held too.
- **One more try on a yes.** If the caller confirmed and the model said nothing, or said it
  was done without calling the tool, `run_turn` asks the model once more (`CONFIRMED_NOTE`).
  If it still does nothing, the bot says "Sorry, I haven't completed that yet. Shall I go
  ahead?" (ends with a question, so the next yes counts).
- **A booking that went through is always announced.** The model sometimes sends an empty last
  message after the tool; the bot then says a fixed line (`ACTION_DONE_REPLIES`) instead of
  "Could you repeat that?".
- The Sessions view now shows a failed tool call as failed (the success check could not read
  the tool's JSON text).

## End of the caller's turn
Pipecat's end-of-turn model (Smart Turn v3) decides when the caller has finished. When it thinks
a sentence is unfinished, it waits `TURN_END_SILENCE_SECS` (1.5 s, `pipecat/pipeline.py`) of
silence before ending the turn anyway. Pipecat's default is 3 s, and Smart Turn often takes a
one-word "Yes." for unfinished: every "Yes" waited 2.2 to 2.8 s. A caller who pauses longer
than 1.5 s in the middle of a sentence is now answered at the pause.

Short answers do not wait at all: `ShortAnswerTurnStop` (`pipecat/turn_end.py`) is pipecat's stop strategy plus one rule. When the caller has stopped speaking and the final transcript is a short answer (up to 3 words, not ending in "is", "to", "my", "with"...), the turn ends at once, even if Smart Turn said "unfinished". In the recorded calls 88 of the 109 turn ends that took more than 1 s were such answers ("Yes.", "Twelve.", "Cardiology."), and each waited about 2.7 s. Full sentences were never slow here: the turn ends when Gnani's transcript arrives (about 0.85 s after the caller stops; Gnani has no setting to make that shorter).

## Filler lines while the bot works
`nodes/filler.py`. At most **one** short line per turn, in the caller's language. Lines are
short because every character is billed by text to speech.
- **Tool line**, when a slow tool starts (patient lookup, slots, booking...). Each kind has
  several wordings (`LINES`) and the same one is never used twice in a row. English lines
  can name the doctor: "Checking Dr. Priya Nair's times." (the name comes from the
  directory; Hindi and Telugu lines don't use it).
- **No line without a tool.** A question the model can answer from the call record or the
  directory ("What is my name?", "Okay bye.") gets no line, however long the model takes.
  Nothing is said just because the model is slow.
- **Early line for a certain tool.** A "yes" to "Shall I book / cancel / move it?", or to the
  phone number read back after the caller already gave their name, always leads to a tool. Its
  line is said at once (`filler.early_line`), not after the model has decided (1-5 s). The tool
  then says no second line.
`TOOL_KINDS` decides which tool gets which tool line.

## Sessions view (conversation, tools, latency and cost per response)
Every session is saved in the `voice_sessions` table, and every response in
`session_turns`: what the caller said, the filler line and the answer, the tools that ran
(with their time and whether they succeeded), the latency (first words, full answer, time
spent waiting for the model) and the cost (LLM tokens per model, TTS characters, STT
seconds). The **Sessions** button in the UI lists them; click one to see its conversation.

The voice bot serves the data on its own port (7860), and the frontend proxies `/api`:
- `GET /api/sessions` - the latest sessions with their totals
- `GET /api/sessions/{id}` - one session with all its responses

Recording happens in `pipecat/session_cost.py` (`TurnRecord`), saving and reading in
`services/session_log_service.py`.

**Latency of each module**, per response (and averaged per session):
```
caller starts speaking -> ... -> caller stops speaking -> [STT] -> transcript
   -> [turn detection] -> agent starts -> [LLM + tools] -> first text -> [TTS] -> first audio

END-TO-END        = caller stops speaking  -> first audio
FROM SPEECH START = caller starts speaking -> first audio (includes the time spent speaking)
LLM TTFT          = first model request of the answer -> its first token
```
The speech-to-text service records when the caller started the sentence (a pause shorter
than 3 s, `SAME_SENTENCE_PAUSE_SECS`, stays in the same sentence), when they stopped
speaking and when the transcript arrived. Gemini is streamed so the LLM callback
(`LLMUsageCounter.on_llm_new_token`) sees the first token; the reply is still spoken once
it is complete. `VoiceGraph` records when the first text went to text to speech, and
`TTSUsageCounter` when the first audio came out. A response is saved once its first
audio is out (or after 5 s, e.g. when it was interrupted). The time is measured when the
audio leaves the bot; the network to the browser adds a little more.

**Usage and cost per module:** LLM input tokens, output tokens and requests (per model),
TTS characters, STT audio seconds and transcript characters, each with its cost, and the
combined total.

## Memory
- **Conversation history** is kept in memory per caller by the LangGraph checkpointer.
  It is cleared when the voice bot restarts.
- **Call details** (patient, reason, doctor, date, booking result...) are fields of
  `HospitalState`, also in memory and cleared when the bot restarts. The `call_states` table
  gets a booking, move or cancellation at once, and the whole record when the call ends (see
  "The record of the call lives in `HospitalState`").

## Run
From the project root:
```powershell
.\voice_agent\Scripts\python.exe -m backend.main               # create tables (once)
.\voice_agent\Scripts\python.exe -m backend.db.seed            # sample data (once)
.\voice_agent\Scripts\python.exe -m backend.db.add_slots --until 2027-01-15   # more slots later, whenever they run out
.\voice_agent\Scripts\python.exe -m backend.mcp_server.mcp     # terminal 1
.\voice_agent\Scripts\python.exe -m backend.pipecat.pipeline   # terminal 2
```

## Tests
```powershell
.\voice_agent\Scripts\python.exe -m pytest
```

## Silent caller: "Are you still there?"
When the caller says nothing for IDLE_NUDGE_SECONDS (default 10, counted from the moment the bot stops speaking), the bot says a fixed line in the caller's language (pipecat/idle_nudge.py): "Hello, are you still there?", then "I'm still here. Tell me when you're ready.". After two lines it stays quiet until the caller speaks again. The lines are not written by the AI model, so they cost only the voice and come at once. No line is said while the bot is still making an answer (VoiceGraph.busy). IDLE_NUDGE_SECONDS=0 turns it off.

## Full names
The bot always says the patient's full name and the doctor's full name with "Dr." ("Dr. Arjun Mehta", never "Dr. Mehta"), as the prompt says. The patient's name goes into the record in one English spelling (
ame_in_english_letters, in 
odes/auto_save.py), and the tool result the model reads gets the same spelling (_with_record_facts in 
odes/agent_runner.py), so a name stored as "केसरी राजा शेखर" is always said "Kesari Raja Shekhar". The database keeps the name as it was saved.

## Mixed-language sentences
Speech-to-text tags every sentence with a language, and on mixed speech the tag is often wrong ("I want to meet కావ్య రెడ్డి." came back as Telugu). 
eply_language (pipecat/language_tracker.py) therefore switches the reply language only when more than half of the caller's words are written in the new language's script (mostly_written_in; spoken numbers are not counted). Otherwise the bot keeps the language it is speaking.

## New callers: no record, then register
- When no patient has the number, identify_patient and ind_patient_by_phone return 
eason: no_phone_match with NO_RECORD_MESSAGE: the bot says no record was found and asks if the caller wants to register.
- 
egister_patient is refused (
odes/confirmation.py) unless the caller said yes to a question about registering, answered the age question, and is not already in the record. A model once registered a caller with a made-up age (30) and then registered them a second time.
- A phone number is only searched if the caller said it (PHONE_NOT_SAID).
- I've registered you / Thank you for registering is held back when nobody was registered (CLAIM_REGISTERED).
- Booking with only a department: the bot names that department's doctors and asks which one before looking up times.
