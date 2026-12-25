// Sessions view: the list of saved calls, and one call's conversation with the
// tools, latency and cost of every response.
//
// Data comes from the voice bot (backend/pipecat/pipeline.py):
//   GET /api/sessions        -> the latest sessions with their totals
//   GET /api/sessions/{id}   -> one session with all its responses ("turns")
//
// Every text from the server is set with textContent (never innerHTML), so a
// transcript can't inject HTML into the page.

import { apiUrl } from "./config.js";

const listEl = document.getElementById("history-list");
const detailEl = document.getElementById("history-detail");

const rupees = (value) => `₹${(value || 0).toFixed(4)}`;
const number = (value) => (value || 0).toLocaleString("en-IN");
const seconds = (ms) => `${((ms || 0) / 1000).toFixed(1)} s`;

function minutesAndSeconds(totalSeconds) {
  const total = Math.floor(totalSeconds || 0);
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function localTime(isoTime) {
  return isoTime ? new Date(isoTime).toLocaleString() : "";
}

// Small helper to build an element: el("span", "tag", "text")
function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

// The hosted bot protects the transcripts with a key (SESSIONS_API_KEY on the server).
// It is asked for once and kept for this browser tab only.
const KEY_STORAGE = "sessions-api-key";

async function getJson(path) {
  const url = apiUrl(path);
  for (let attempt = 0; attempt < 2; attempt++) {
    const key = sessionStorage.getItem(KEY_STORAGE);
    const response = await fetch(url, { headers: key ? { Authorization: `Bearer ${key}` } : {} });
    if (response.status === 401 && attempt === 0) {
      const entered = window.prompt("Enter the sessions key (SESSIONS_API_KEY on the server):");
      if (!entered) break;
      sessionStorage.setItem(KEY_STORAGE, entered.trim());
      continue;
    }
    if (response.status === 401) sessionStorage.removeItem(KEY_STORAGE); // wrong key: ask again next time
    if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
    return response.json();
  }
  throw new Error(`${url}: a sessions key is needed`);
}

// ---------------------------------------------------------------------------
// List of sessions
// ---------------------------------------------------------------------------
export async function showSessionList() {
  detailEl.hidden = true;
  listEl.hidden = false;
  listEl.replaceChildren(el("h2", "", "Sessions"), el("p", "", "Loading…"));

  let sessions;
  try {
    sessions = await getJson("/api/sessions");
  } catch (error) {
    listEl.replaceChildren(el("h2", "", "Sessions"), el("p", "", "Could not load sessions. Is the voice bot running?"));
    console.error(error);
    return;
  }

  const rows = sessions.map((session) => {
    const row = el("button", "session-row");
    row.append(
      el("span", "", `#${session.id}`),
      el("span", "when", localTime(session.started_at)),
      session.ended_at
        ? el("span", "", `Total time ${minutesAndSeconds(session.seconds)}`)
        : el("span", "tag live", "live"),
      el("span", "", `${session.turn_count} responses`),
      el("span", "money", rupees(session.total_rupees)),
    );
    row.addEventListener("click", () => showSession(session.id));
    return row;
  });

  listEl.replaceChildren(el("h2", "", "Sessions"), ...(rows.length ? rows : [el("p", "", "No sessions yet. Press Start to make one.")]));
}

// ---------------------------------------------------------------------------
// One session: the conversation, response by response
// ---------------------------------------------------------------------------
async function showSession(sessionId) {
  let session;
  try {
    session = await getJson(`/api/sessions/${sessionId}`);
  } catch (error) {
    console.error(error);
    return;
  }

  const back = el("button", "btn small", "← All sessions");
  back.addEventListener("click", showSessionList);

  const head = el("div", "detail-head");
  head.append(back, el("h2", "", `Session #${session.id}`), session.ended_at ? el("span") : el("span", "tag live", "live"));

  const when = el(
    "div",
    "detail-totals",
    `Started ${localTime(session.started_at)} · ` +
      `${session.ended_at ? "Total time" : "Time so far"} ${minutesAndSeconds(session.seconds)} (Start to Stop) · ` +
      `${session.turn_count} responses`,
  );
  const totals = usageTable({
    llm_requests: session.llm_requests,
    llm_input_tokens: session.llm.input_tokens,
    llm_cached_tokens: session.llm.cached_tokens,
    llm_output_tokens: session.llm.output_tokens,
    llm_rupees: session.llm.rupees,
    tts_characters: session.tts.characters,
    tts_rupees: session.tts.rupees,
    stt_seconds: session.stt.seconds_sent,
    stt_characters: session.stt_characters,
    stt_rupees: session.stt.rupees,
    total_rupees: session.total_rupees,
    models: [],
  });
  const averages = latencyRow(session.average_latency_ms, "Average latency per answer");
  detailEl.replaceChildren(head, when, averages, totals, ...session.turns.map(turnCard));
  listEl.hidden = true;
  detailEl.hidden = false;
}

function turnCard(turn) {
  const card = el("div", "turn");

  if (turn.user_text) {
    const said = el("div", "said");
    said.append(el("span", "who", `You${turn.language ? ` (${turn.language})` : ""}`), document.createTextNode(turn.user_text));
    card.append(said);
  }

  const answer = el("div", "said");
  answer.append(el("span", "who", turn.kind === "greeting" ? "Assistant (greeting)" : "Assistant"));
  if (turn.filler) answer.append(el("span", "filler", `${turn.filler} `));
  answer.append(document.createTextNode(turn.reply || "(no answer)"));
  if (turn.kind === "interrupted") answer.append(" ", el("span", "tag warn", "interrupted"));
  card.append(answer);

  card.append(turnMeta(turn));
  return card;
}

function turnMeta(turn) {
  const meta = el("div", "meta");

  if (turn.kind === "greeting") {
    meta.append(el("div", "", "Played from the cached audio file · no model request · ₹0"));
    return meta;
  }

  meta.append(latencyRow(turn, "Latency"));

  // Tools, with their time. Hover a tool to see its arguments.
  const chips = el("div", "chips");
  chips.append(el("span", "", "Tools:"));
  if (!turn.tools.length) chips.append(el("span", "", "none"));
  for (const tool of turn.tools) {
    const chip = el("span", tool.ok ? "chip" : "chip failed", `${tool.name} ${tool.ms} ms ${tool.ok ? "✓" : "✗"}`);
    chip.title = tool.arguments;
    chips.append(chip);
  }
  meta.append(chips);

  meta.append(usageTable(turn));
  return meta;
}

// ---------------------------------------------------------------------------
// Latency: every step of a response, in the order they happen
//   caller starts speaking -> caller stops speaking -> STT -> turn detection
//   -> LLM + tools -> TTS -> first audio
// ---------------------------------------------------------------------------
const LATENCY_STEPS = [
  ["end_to_end_ms", "End-to-end", "caller stopped speaking → bot's first audio"],
  ["speech_start_to_audio_ms", "From speech start", "caller started speaking → bot's first audio (includes the time spent speaking)"],
  ["stt_ms", "STT", "caller stopped speaking → transcript arrived"],
  ["turn_wait_ms", "Turn detection", "transcript → pipecat decided the caller had finished"],
  ["llm_ttft_ms", "LLM TTFT", "first model request of this answer → its first token"],
  ["llm_ms", "LLM", "time waiting for the model (all requests of this answer)"],
  ["tools_ms", "Tools", "time spent in tool calls"],
  ["tts_ms", "TTS", "first text sent to the voice → first audio back"],
  ["total_ms", "Answer ready", "agent start → full answer text"],
];

function latencyRow(times, title) {
  const row = el("div", "latency");
  row.append(el("span", "latency-title", `${title}:`));
  for (const [key, label, explanation] of LATENCY_STEPS) {
    const value = times[key];
    const isMain = key === "end_to_end_ms" || key === "speech_start_to_audio_ms";
    const cell = el("span", isMain ? "step main" : "step");
    cell.append(el("span", "step-label", label), el("span", "step-value", value == null ? "–" : seconds(value)));
    cell.title = explanation;
    row.append(cell);
  }
  return row;
}

// ---------------------------------------------------------------------------
// Usage and cost per module, and combined
// ---------------------------------------------------------------------------
function usageTable(usage) {
  const models = (usage.models || []).map((m) => `${m.model} ${m.requests}×`).join(", ");
  // Older sessions were saved before cached tokens were counted (null).
  const cached = usage.llm_cached_tokens ? ` (${number(usage.llm_cached_tokens)} cached)` : "";
  const rows = [
    [
      "LLM",
      `${number(usage.llm_input_tokens)} input tokens${cached} · ${number(usage.llm_output_tokens)} output tokens · ` +
        `${number(usage.llm_requests)} requests${models ? ` (${models})` : ""}`,
      usage.llm_rupees,
    ],
    ["TTS", `${number(usage.tts_characters)} characters`, usage.tts_rupees],
    ["STT", `${(usage.stt_seconds || 0).toFixed(1)} s audio · ${number(usage.stt_characters)} characters`, usage.stt_rupees],
  ];

  const table = el("table", "usage");
  const head = el("tr");
  head.append(el("th", "", "Module"), el("th", "", "Usage"), el("th", "money", "Cost"));
  table.append(head);
  for (const [module, text, cost] of rows) {
    const row = el("tr");
    row.append(el("td", "", module), el("td", "", text), el("td", "money", rupees(cost)));
    table.append(row);
  }
  const total = el("tr", "total");
  total.append(el("td", "", "Total"), el("td", "", "LLM + TTS + STT"), el("td", "money", rupees(usage.total_rupees)));
  table.append(total);
  return table;
}