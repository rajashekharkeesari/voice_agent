import { PipecatClient, RTVIEvent } from "@pipecat-ai/client-js";
import { LiveKitTransport } from "@pipecat-ai/livekit-transport";

import { apiUrl } from "./config.js";
import { showSessionList } from "./sessions.js";

// ---------------------------------------------------------------------------
// DOM references
// ---------------------------------------------------------------------------
const chatEl = document.getElementById("chat");
const emptyStateEl = document.getElementById("empty-state");
const connectBtn = document.getElementById("connect-btn");
const micBtn = document.getElementById("mic-btn");
const statusDot = document.getElementById("status-dot");
const statusText = document.getElementById("status-text");
const levelFill = document.getElementById("level-fill");
const botAudio = document.getElementById("bot-audio");
const costsEl = document.getElementById("costs");

// The Pipecat runner's /start endpoint. It answers with a session id and the ICE (STUN/TURN)
// servers the bot uses; the client then sends its WebRTC offer to /sessions/{id}/api/offer.
// The TURN servers are what make audio work when the bot is hosted (Render has no incoming UDP).
const START_ENDPOINT = apiUrl("/start");

// ---------------------------------------------------------------------------
// Chat rendering
// ---------------------------------------------------------------------------
// We keep a reference to the "live" message bubble for each role so that
// streamed/partial transcripts update in place instead of creating a new
// bubble for every token.
let liveUserBubble = null;
let liveBotBubble = null;

function hideEmptyState() {
  if (emptyStateEl) emptyStateEl.style.display = "none";
}

function createBubble(role) {
  hideEmptyState();
  const row = document.createElement("div");
  row.className = `msg ${role}`;

  const who = document.createElement("span");
  who.className = "who";
  who.textContent = role === "user" ? "You" : "Assistant";

  const text = document.createElement("div");
  text.className = "text";

  row.appendChild(who);
  row.appendChild(text);
  chatEl.appendChild(row);
  chatEl.scrollTop = chatEl.scrollHeight;
  return text;
}

function appendUserTranscript(data) {
  // data: { text, final, timestamp, user_id }
  if (!data.text) return;
  if (!liveUserBubble) {
    liveUserBubble = createBubble("user");
  }
  liveUserBubble.textContent = data.text;
  liveUserBubble.parentElement.classList.toggle("partial", !data.final);
  chatEl.scrollTop = chatEl.scrollHeight;

  // Once the user turn is final, close the bubble so the next utterance
  // starts a fresh one.
  if (data.final) {
    liveUserBubble = null;
  }
}

// Bot text arrives as "bot-output" segments. The same sentence can be sent more
// than once (an early "new" message and a later "completed" one, sometimes with
// a different segment_id), so we dedupe by segment_id AND by normalized text.
// A new bubble is started for every bot response (see onBotLlmStarted).
let botSegments = new Map(); // segment_id -> <span>
let botSeenText = new Set(); // normalized sentences already shown

const normalize = (s) => s.replace(/\s+/g, " ").trim();

function appendBotOutput(data) {
  // data: { text, segment_id, will_be_spoken, spoken_status, ... }
  if (!data || !data.text) return;
  const text = normalize(data.text);
  if (!text) return;

  if (!liveBotBubble) {
    liveBotBubble = createBubble("bot");
    botSegments = new Map();
    botSeenText = new Set();
  }

  // Same segment re-sent (e.g. new -> completed): update in place.
  const known = data.segment_id != null ? botSegments.get(data.segment_id) : null;
  if (known) {
    known.textContent = text;
    botSeenText.add(text);
    return;
  }
  // Same sentence under a different id: ignore.
  if (botSeenText.has(text)) return;

  const span = document.createElement("span");
  span.textContent = text;
  if (botSeenText.size > 0) liveBotBubble.appendChild(document.createTextNode(" "));
  liveBotBubble.appendChild(span);
  botSeenText.add(text);
  if (data.segment_id != null) botSegments.set(data.segment_id, span);
  chatEl.scrollTop = chatEl.scrollHeight;
}

// ---------------------------------------------------------------------------
// Session cost panel
// ---------------------------------------------------------------------------
// The bot sends {type: "session-cost", ...} every second (backend/pipecat/session_cost.py).
// One session = from clicking Start to clicking Stop.
const rupees = (value) => `₹${(value || 0).toFixed(4)}`;
const number = (value) => (value || 0).toLocaleString("en-IN");

function minutesAndSeconds(seconds) {
  const total = Math.floor(seconds || 0);
  const mm = String(Math.floor(total / 60)).padStart(2, "0");
  const ss = String(total % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function setText(id, text) {
  document.getElementById(id).textContent = text;
}

function showCosts(cost) {
  setText("cost-time", minutesAndSeconds(cost.seconds));
  setText("cost-total", rupees(cost.total_rupees));

  const cached = cost.llm.cached_tokens ? ` (${number(cost.llm.cached_tokens)} cached)` : "";
  setText("cost-llm-tokens", `${number(cost.llm.input_tokens)} in${cached} · ${number(cost.llm.output_tokens)} out`);
  setText("cost-llm", rupees(cost.llm.rupees));

  setText("cost-tts-chars", `${number(cost.tts.characters)} characters`);
  setText("cost-tts", rupees(cost.tts.rupees));

  setText("cost-stt-secs", `${cost.stt.seconds_sent.toFixed(1)} s sent of ${cost.stt.seconds_heard.toFixed(1)} s`);
  setText("cost-stt", rupees(cost.stt.rupees));

  // One line per model, e.g. "gemini-3.5-flash-lite: 4 requests, 6,120 in / 85 out, ₹0.0624"
  setText(
    "cost-models",
    cost.llm.models
      .map((m) => `${m.model}: ${m.requests} requests, ${number(m.input_tokens)} in / ${number(m.output_tokens)} out, ${rupees(m.rupees)}`)
      .join("  ·  "),
  );
}

function startCostPanel() {
  costsEl.hidden = false;
  costsEl.classList.remove("ended");
  setText("cost-state", "This session");
  setText("cost-time-label", "Time");
  showCosts({
    seconds: 0,
    total_rupees: 0,
    llm: { input_tokens: 0, output_tokens: 0, rupees: 0, models: [] },
    tts: { characters: 0, rupees: 0 },
    stt: { seconds_sent: 0, seconds_heard: 0, rupees: 0 },
  });
}

function endCostPanel() {
  costsEl.classList.add("ended");
  setText("cost-state", "Session ended · total");
  setText("cost-time-label", "Total time"); // Start to Stop
}

// ---------------------------------------------------------------------------
// Status helpers
// ---------------------------------------------------------------------------
function setStatus(state, label) {
  statusDot.dataset.state = state; // styled via CSS
  statusText.textContent = label;
}

// ---------------------------------------------------------------------------
// Pipecat client
// ---------------------------------------------------------------------------
const pcClient = new PipecatClient({
  // Standard WebRTC mic preprocessing in the browser; VAD and turn detection run on the backend.
  transport: new LiveKitTransport({
    audioCaptureDefaults: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  }),
  enableMic: true, // record and stream the microphone
  enableCam: false,
  callbacks: {
    onConnected: () => setStatus("connecting", "Connected"),
    onBotReady: () => {
      setStatus("connected", "Listening");
      micBtn.disabled = false;
    },
    onDisconnected: () => {
      connected = false;
      connectBtn.textContent = "Start";
      connectBtn.classList.add("primary");
      connectBtn.classList.remove("danger");
      connectBtn.disabled = false;
      setStatus("idle", "Disconnected");
      endCostPanel(); // keep the last numbers as the session total
      micBtn.disabled = true;
      liveUserBubble = null;
      liveBotBubble = null;
      levelFill.style.width = "0%";
    },
    // Every bot response (greeting, each reply) gets its own bubble.
    onBotLlmStarted: () => {
      liveBotBubble = null;
    },
    onBotStartedSpeaking: () => setStatus("speaking", "Assistant speaking"),
    onBotStoppedSpeaking: () => setStatus("connected", "Listening"),
    onUserStartedSpeaking: () => {
      // Starting a new user turn ends the previous bot turn.
      liveBotBubble = null;
    },

    // Transcript events drive the chat UI.
    onUserTranscript: (data) => appendUserTranscript(data),
    onBotOutput: (data) => appendBotOutput(data),

    // Session cost from the bot.
    onServerMessage: (data) => {
      if (data?.type === "session-cost") showCosts(data);
    },

    // Local mic level -> meter
    onLocalAudioLevel: (level) => {
      levelFill.style.width = `${Math.min(100, Math.round(level * 100))}%`;
    },

    onError: (message) => {
      console.error("[pipecat error]", message);
      setStatus("error", "Error — see console");
    },
  },
});

// Play the bot's audio track through the hidden <audio> element.
pcClient.on(RTVIEvent.TrackStarted, (track, participant) => {
  if (participant?.local || track.kind !== "audio") return;
  const stream = new MediaStream([track]);
  botAudio.srcObject = stream;
  botAudio.play().catch((e) => console.warn("Audio playback blocked:", e));
});

// ---------------------------------------------------------------------------
// Connection lifecycle
// ---------------------------------------------------------------------------
let connected = false;

async function connect() {
  try {
    connectBtn.disabled = true;
    setStatus("connecting", "Connecting…");
    startCostPanel(); // a new session starts at zero

    // Initialize local media (prompts for mic permission) then negotiate
    // the LiveKit WebRTC connection with the Pipecat bot.
    await pcClient.startBotAndConnect({
      endpoint: START_ENDPOINT,
      requestData: { transport: "livekit" },
    });

    connected = true;
    connectBtn.textContent = "Stop";
    connectBtn.classList.remove("primary");
    connectBtn.classList.add("danger");
  } catch (e) {
    console.error("Failed to connect:", e);
    setStatus("error", "Connection failed");
  } finally {
    connectBtn.disabled = false;
  }
}

async function disconnect() {
  try {
    connectBtn.disabled = true;
    await pcClient.disconnect();
  } catch (e) {
    console.error("Error during disconnect:", e);
  } finally {
    connected = false;
    connectBtn.textContent = "Start";
    connectBtn.classList.add("primary");
    connectBtn.classList.remove("danger");
    connectBtn.disabled = false;
  }
}

connectBtn.addEventListener("click", () => {
  if (connected) {
    disconnect();
  } else {
    connect();
  }
});

// ---------------------------------------------------------------------------
// Mic mute toggle
// ---------------------------------------------------------------------------
let micMuted = false;
micBtn.addEventListener("click", () => {
  micMuted = !micMuted;
  pcClient.enableMic(!micMuted);
  micBtn.textContent = micMuted ? "Unmute mic" : "Mute mic";
  micBtn.classList.toggle("muted", micMuted);
});

// ---------------------------------------------------------------------------
// Sessions view (see sessions.js): switch between the live call and saved sessions
// ---------------------------------------------------------------------------
const sessionsBtn = document.getElementById("sessions-btn");
const historyEl = document.getElementById("history");

sessionsBtn.addEventListener("click", () => {
  const showHistory = historyEl.hidden;
  historyEl.hidden = !showHistory;
  chatEl.hidden = showHistory;
  sessionsBtn.textContent = showHistory ? "Back to call" : "Sessions";
  if (showHistory) showSessionList();
});

// Clean up the connection if the tab is closed.
window.addEventListener("beforeunload", () => {
  if (connected) pcClient.disconnect();
});

setStatus("idle", "Disconnected");
