"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import {
  Phone,
  PhoneOff,
  Mic,
  MicOff,
  Clock,
  IndianRupee,
  Cpu,
  Volume2,
  AudioWaveform,
  MessageSquareText,
  Sparkles,
  User,
  Bot,
  SlidersHorizontal,
  UserRoundCheck,
} from "lucide-react";
const VoiceOrb = dynamic(() => import("@/components/VoiceOrb"), { ssr: false });
const WaveformBars = dynamic(() => import("@/components/WaveformBars"), { ssr: false });
import { useToast } from "@/components/ToastProvider";
import { useAppShell } from "@/components/AppShell";
import { apiFetch, apiUrl, formatDuration, formatNumber, formatRupees } from "@/lib/api";

const EMPTY_COST = {
  seconds: 0,
  total_rupees: 0,
  llm: { input_tokens: 0, output_tokens: 0, cached_tokens: 0, rupees: 0, models: [] },
  tts: { characters: 0, rupees: 0 },
  stt: { seconds_sent: 0, seconds_heard: 0, rupees: 0 },
};

const DOMAIN_STARTER_PROMPTS = {
  hospital: [
    "I'm Raj Kumar, my number is 9876543210",
    "Book a cardiology appointment tomorrow",
    "What slots are available today?",
  ],
  clinic: [
    "I'm Raj Kumar, my number is 9876543210",
    "Book a general consultation tomorrow",
    "What are your clinic hours and consultation fees?",
  ],
  dental: [
    "I'm Raj Kumar, my number is 9876543210",
    "Book a dental checkup tomorrow",
    "Which dentists are available this week?",
  ],
  diagnostic_lab: [
    "I want to book a Full Body Health Checkup",
    "How much is a CBC blood test?",
    "Is fasting required before the test?",
  ],
  salon: [
    "Book a haircut with Riya tomorrow",
    "What services and prices do you offer?",
    "What slots are free this weekend?",
  ],
  real_estate: [
    "Show me 3 BHK apartments in Gachibowli",
    "I'd like to schedule a site visit tomorrow",
    "What properties are available under 1 crore?",
  ],
  customer_support: [
    "What is your refund policy?",
    "I need help tracking my order",
    "Can I speak to a support specialist?",
  ],
  service_desk: [
    "I need to raise an IT support request",
    "What are your support hours?",
    "Escalate this issue to a technician",
  ],
  generic: [
    "What services do you offer?",
    "What are your opening hours?",
    "I'd like to make a booking",
  ],
};

const normalize = (s) => s.replace(/\s+/g, " ").trim();

export default function TestCallPage() {
  const { toast } = useToast();
  const { activeAgent: shellAgent } = useAppShell();

  const [activeAgent, setActiveAgent] = useState(shellAgent || null);
  const [callState, setCallState] = useState("idle");
  const [connected, setConnected] = useState(false);
  const [busy, setBusy] = useState(false);
  const [micMuted, setMicMuted] = useState(false);
  const [audioLevel, setAudioLevel] = useState(0);
  const [messages, setMessages] = useState([]);
  const [cost, setCost] = useState(null);
  const [costEnded, setCostEnded] = useState(false);

  const botAudioRef = useRef(null);
  const pcClientRef = useRef(null);
  const chatEndRef = useRef(null);

  const liveUserIdRef = useRef(null);
  const liveBotIdRef = useRef(null);
  const botSegmentsRef = useRef(new Map());
  const botSeenTextRef = useRef(new Set());

  useEffect(() => {
    if (shellAgent) {
      setActiveAgent(shellAgent);
      return;
    }
    try {
      const cached = localStorage.getItem("carevoice-active-agent");
      if (cached) setActiveAgent(JSON.parse(cached));
    } catch {
      // ignore invalid cache
    }
  }, [shellAgent]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const appendUserTranscript = useCallback((data) => {
    if (!data?.text) return;
    setMessages((prev) => {
      if (!liveUserIdRef.current) {
        const id = `u-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
        liveUserIdRef.current = id;
        const next = [
          ...prev,
          { id, role: "user", text: data.text, final: !!data.final },
        ];
        if (data.final) liveUserIdRef.current = null;
        return next;
      }
      const targetId = liveUserIdRef.current;
      const next = prev.map((m) =>
        m.id === targetId ? { ...m, text: data.text, final: !!data.final } : m,
      );
      if (data.final) liveUserIdRef.current = null;
      return next;
    });
  }, []);

  const appendBotOutput = useCallback((data) => {
    if (!data?.text) return;
    const text = normalize(data.text);
    if (!text) return;

    if (!liveBotIdRef.current) {
      liveBotIdRef.current = `b-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      botSegmentsRef.current = new Map();
      botSeenTextRef.current = new Set();
    }
    const targetId = liveBotIdRef.current;
    const segId = data.segment_id;

    if (segId != null && botSegmentsRef.current.has(segId)) {
      botSegmentsRef.current.set(segId, text);
      botSeenTextRef.current.add(text);
    } else if (botSeenTextRef.current.has(text)) {
      return;
    } else {
      const key = segId != null ? segId : `idx-${botSegmentsRef.current.size}`;
      botSegmentsRef.current.set(key, text);
      botSeenTextRef.current.add(text);
    }

    const combined = Array.from(botSegmentsRef.current.values()).join(" ");
    setMessages((prev) => {
      const exists = prev.some((m) => m.id === targetId);
      if (!exists) {
        return [...prev, { id: targetId, role: "bot", text: combined, final: true }];
      }
      return prev.map((m) => (m.id === targetId ? { ...m, text: combined } : m));
    });
  }, []);

  useEffect(() => {
    let cancelled = false;
    let client = null;

    Promise.all([
      import("@pipecat-ai/client-js"),
      import("@pipecat-ai/livekit-transport"),
    ])
      .then(([{ PipecatClient, RTVIEvent }, { LiveKitTransport }]) => {
        if (cancelled) return;
        client = new PipecatClient({
          transport: new LiveKitTransport({
            audioCaptureDefaults: {
              echoCancellation: true,
              noiseSuppression: true,
              autoGainControl: true,
            },
          }),
          enableMic: true,
          enableCam: false,
          callbacks: {
            onConnected: () => setCallState("connecting"),
            onBotReady: () => {
              setCallState("connected");
              setConnected(true);
            },
            onDisconnected: () => {
              setConnected(false);
              setBusy(false);
              setCallState("idle");
              setAudioLevel(0);
              setCostEnded(true);
              liveUserIdRef.current = null;
              liveBotIdRef.current = null;
            },
            onBotLlmStarted: () => {
              liveBotIdRef.current = null;
            },
            onBotStartedSpeaking: () => setCallState("speaking"),
            onBotStoppedSpeaking: () => setCallState("connected"),
            onUserStartedSpeaking: () => {
              liveBotIdRef.current = null;
            },
            onUserTranscript: appendUserTranscript,
            onBotOutput: appendBotOutput,
            onServerMessage: (data) => {
              if (data?.type === "session-cost") {
                setCost(data);
                setCostEnded(false);
              }
            },
            onLocalAudioLevel: (level) => setAudioLevel(level),
            onError: (err) => {
              console.error("[pipecat error]", err);
              setCallState("error");
              toast("Voice connection error — see browser console.", "error");
            },
          },
        });

        client.on(RTVIEvent.TrackStarted, (track, participant) => {
          if (participant?.local || track.kind !== "audio" || !botAudioRef.current) return;
          botAudioRef.current.srcObject = new MediaStream([track]);
          botAudioRef.current.play().catch((e) => console.warn("Audio playback blocked:", e));
        });

        pcClientRef.current = client;
      })
      .catch((err) => {
        console.error("Failed to load voice SDK:", err);
        toast("Could not load voice SDK.", "error");
      });

    return () => {
      cancelled = true;
      try {
        client?.disconnect();
      } catch {
        // ignore cleanup error
      }
      pcClientRef.current = null;
    };
  }, [appendBotOutput, appendUserTranscript, toast]);

  const handleToggleCall = async () => {
    const client = pcClientRef.current;
    if (!client) return;

    if (connected) {
      setBusy(true);
      try {
        await client.disconnect();
      } catch (e) {
        console.error("Error disconnecting:", e);
      } finally {
        setConnected(false);
        setBusy(false);
        setCallState("idle");
        setCostEnded(true);
      }
      return;
    }

    setBusy(true);
    setCallState("connecting");
    setMessages([]);
    setCost(EMPTY_COST);
    setCostEnded(false);
    setMicMuted(false);
    liveUserIdRef.current = null;
    liveBotIdRef.current = null;

    try {
      await client.startBotAndConnect({
        endpoint: apiUrl("/start"),
        requestData: {
          transport: "livekit",
          body: activeAgent?.id ? { agent_id: activeAgent.id } : {},
        },
      });
      setConnected(true);
    } catch (e) {
      console.error("Failed to connect:", e);
      setCallState("error");
      toast("Could not start call. Ensure the voice bot is running.", "error");
    } finally {
      setBusy(false);
    }
  };

  const handleToggleMic = () => {
    const client = pcClientRef.current;
    if (!client || !connected) return;
    const nextMuted = !micMuted;
    setMicMuted(nextMuted);
    client.enableMic(!nextMuted);
  };

  const handleHandoffToHuman = async () => {
    try {
      const res = await apiFetch(
        `/api/telephony/transfer?caller_name=${encodeURIComponent("Live Caller")}&reason=${encodeURIComponent(`Human handoff requested during call with ${agentLabel}`)}`,
        { method: "POST" },
      );
      if (res.ok) {
        toast(res.message || "Handed off to human front desk.", "success");
      } else {
        toast(res.message || "Could not hand off call.", "error");
      }
    } catch (err) {
      toast(`Handoff failed: ${err.message}`, "error");
    }
  };

  const agentLabel = activeAgent?.agent_name || "Assistant";
  const businessLabel = activeAgent?.business_name || "";

  const statusLabels = {
    idle: {
      label: `Ready to test ${agentLabel}`,
      pill: "border-[#DCE3E8] bg-[#EDF1F4] text-[#18222B]",
      dot: "bg-slate-400",
      hint: activeAgent?.greeting_text
        ? `Greeting: “${activeAgent.greeting_text}”`
        : "Press Start Call to talk to your agent in the browser.",
    },
    connecting: {
      label: "Connecting…",
      pill: "border-[#E5C99A] bg-[#FDF6E9] text-[#A66300]",
      dot: "bg-amber-400 animate-pulse",
      hint: "Establishing secure LiveKit audio session…",
    },
    connected: {
      label: "Listening",
      pill: "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]",
      dot: "bg-emerald-400 animate-pulse",
      hint: `Speak naturally — ${agentLabel} is listening.`,
    },
    speaking: {
      label: `${agentLabel} is speaking`,
      pill: "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]",
      dot: "bg-sky-400 animate-pulse",
      hint: "You can interrupt at any time to ask a follow-up.",
    },
    error: {
      label: "Connection issue",
      pill: "border-[#E6C5C5] bg-[#FDF5F5] text-[#A82A2A]",
      dot: "bg-rose-400",
      hint: "Check that the voice bot is running and microphone access is allowed.",
    },
  };
  const statusMeta = statusLabels[callState] || statusLabels.idle;

  return (
    <div className="flex min-h-full flex-col lg:h-full lg:flex-row">
      {/* Left / Main Voice Stage */}
      <section className="relative flex flex-1 flex-col bg-grid-subtle">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#DCE3E8] px-4 py-3 sm:px-6 sm:py-4">
          <div className="flex items-center gap-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-base font-semibold tracking-tight text-[#18222B]">
                  Test Call — {agentLabel}
                </h1>
                {businessLabel && (
                  <span className="rounded-full border border-[#B8DADA] bg-[#EBF4F4] px-2 py-0.5 text-[10px] font-medium text-[#0F6E6E]">
                    {businessLabel}
                  </span>
                )}
              </div>
              <p className="text-xs text-[#566573]">
                Browser voice simulator · powered by LiveKit
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2.5">
            <Link href="/agents" className="btn-secondary !px-3 !py-1.5 !text-xs">
              <SlidersHorizontal className="h-3.5 w-3.5" />
              Configure
            </Link>
            {cost && (
              <div className="hidden items-center gap-2 rounded-full border border-[#DCE3E8] bg-[#F6F8F9] px-3 py-1.5 font-mono text-xs text-[#18222B] tabular-nums sm:flex">
                <Clock className="h-3.5 w-3.5 text-[#566573]" />
                {formatDuration(cost.seconds)}
              </div>
            )}
            <span
              className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium ${statusMeta.pill}`}
            >
              <span className={`h-2 w-2 rounded-full ${statusMeta.dot}`} />
              {statusMeta.label}
            </span>
          </div>
        </div>

        {/* Center Orb Stage */}
        <div className="flex flex-1 flex-col items-center justify-center px-6 py-8">
          <VoiceOrb state={callState} audioLevel={audioLevel} />

          <div className="mt-4 max-w-md text-center">
            <h2 className="text-xl font-semibold tracking-tight text-[#18222B]">
              {statusMeta.label}
            </h2>
            <p className="mt-1.5 text-sm leading-relaxed text-[#566573]">
              {statusMeta.hint}
            </p>
          </div>

          {/* Control Dock */}
          <div className="mt-7 flex items-center gap-3 rounded-md border border-[#DCE3E8] bg-white/95 p-2 ">
            <button
              type="button"
              onClick={handleToggleMic}
              disabled={!connected}
              className={`flex h-11 w-11 items-center justify-center rounded-xl border transition disabled:cursor-not-allowed disabled:opacity-40 ${
                micMuted
                  ? "border-[#E5C99A] bg-amber-500/20 text-[#A66300]"
                  : "border-[#DCE3E8] bg-[#EDF1F4] text-[#18222B] hover:bg-white/[0.09]"
              }`}
              title={micMuted ? "Unmute microphone" : "Mute microphone"}
            >
              {micMuted ? <MicOff className="h-4.5 w-4.5" /> : <Mic className="h-4.5 w-4.5" />}
            </button>

            <button
              type="button"
              onClick={handleToggleCall}
              disabled={busy}
              className={`inline-flex h-11 min-w-[148px] items-center justify-center gap-2 rounded-xl px-5 text-sm font-semibold transition active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60 ${
                connected
                  ? "bg-[#A82A2A] text-white hover:bg-rose-400"
                  : "bg-[#0F6E6E] text-white hover:bg-emerald-400"
              }`}
            >
              {connected ? (
                <>
                  <PhoneOff className="h-4 w-4" />
                  End Call
                </>
              ) : (
                <>
                  <Phone className="h-4 w-4" />
                  {busy ? "Connecting…" : "Start Call"}
                </>
              )}
            </button>

            <div className="hidden border-l border-[#DCE3E8] pl-3 pr-2 sm:block">
              <WaveformBars level={audioLevel} active={connected} muted={micMuted} />
            </div>

            <button
              type="button"
              onClick={handleHandoffToHuman}
              className="inline-flex h-11 items-center justify-center gap-1.5 rounded-xl border border-[#DCE3E8] bg-white px-3.5 text-xs font-medium text-[#18222B] transition-colors hover:border-[#0F6E6E] hover:text-[#0F6E6E]"
              title="Escalate or transfer this caller to a human staff member"
            >
              <UserRoundCheck className="h-4 w-4" />
              <span className="hidden sm:inline">Transfer to human</span>
            </button>
          </div>

          {!connected && messages.length === 0 && (
            <div className="mt-8 flex max-w-lg flex-wrap items-center justify-center gap-2">
              <span className="flex w-full items-center justify-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-[#566573]">
                <Sparkles className="h-3 w-3 text-[#0F6E6E]" />
                Try saying
              </span>
              {(DOMAIN_STARTER_PROMPTS[(activeAgent?.domain_pack || activeAgent?.business_type || "generic").toLowerCase()] || DOMAIN_STARTER_PROMPTS.generic).map((prompt) => (
                <span
                  key={prompt}
                  className="rounded-full border border-[#DCE3E8] bg-[#F6F8F9] px-3 py-1.5 text-xs text-[#18222B]"
                >
                  &ldquo;{prompt}&rdquo;
                </span>
              ))}
            </div>
          )}
        </div>

        {/* Live Telemetry / Session Cost Strip */}
        {cost && (
          <div className="border-t border-[#DCE3E8] bg-white/90 px-6 py-4 ">
            <div className="mb-2.5 flex items-center justify-between text-xs">
              <span className="font-medium text-[#566573]">
                {costEnded ? "Session Ended · Total Cost" : "Live Session Telemetry"}
              </span>
              <span className="flex items-center gap-3 font-mono tabular-nums">
                <span className="text-[#566573]">{formatDuration(cost.seconds)}</span>
                <span
                  className={`flex items-center gap-0.5 font-semibold ${
                    costEnded ? "text-[#18222B]" : "text-[#0F6E6E]"
                  }`}
                >
                  <IndianRupee className="h-3.5 w-3.5" />
                  {(cost.total_rupees || 0).toFixed(4)}
                </span>
              </span>
            </div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              <div className="rounded-xl border border-[#DCE3E8] bg-[#F6F8F9] px-3 py-2">
                <div className="flex items-center justify-between text-[11px] text-[#566573]">
                  <span className="flex items-center gap-1.5">
                    <Cpu className="h-3 w-3 text-[#0F6E6E]" /> LLM Tokens
                  </span>
                  <span className="font-mono text-[#18222B] tabular-nums">
                    {formatRupees(cost.llm?.rupees)}
                  </span>
                </div>
                <div className="mt-1 truncate font-mono text-xs text-[#18222B] tabular-nums">
                  {formatNumber(cost.llm?.input_tokens)} in · {formatNumber(cost.llm?.output_tokens)} out
                </div>
              </div>

              <div className="rounded-xl border border-[#DCE3E8] bg-[#F6F8F9] px-3 py-2">
                <div className="flex items-center justify-between text-[11px] text-[#566573]">
                  <span className="flex items-center gap-1.5">
                    <Volume2 className="h-3 w-3 text-[#0F6E6E]" /> Text to Speech
                  </span>
                  <span className="font-mono text-[#18222B] tabular-nums">
                    {formatRupees(cost.tts?.rupees)}
                  </span>
                </div>
                <div className="mt-1 font-mono text-xs text-[#18222B] tabular-nums">
                  {formatNumber(cost.tts?.characters)} characters
                </div>
              </div>

              <div className="rounded-xl border border-[#DCE3E8] bg-[#F6F8F9] px-3 py-2">
                <div className="flex items-center justify-between text-[11px] text-[#566573]">
                  <span className="flex items-center gap-1.5">
                    <AudioWaveform className="h-3 w-3 text-[#A66300]" /> Speech to Text
                  </span>
                  <span className="font-mono text-[#18222B] tabular-nums">
                    {formatRupees(cost.stt?.rupees)}
                  </span>
                </div>
                <div className="mt-1 font-mono text-xs text-[#18222B] tabular-nums">
                  {(cost.stt?.seconds_sent || 0).toFixed(1)}s sent /{" "}
                  {(cost.stt?.seconds_heard || 0).toFixed(1)}s heard
                </div>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* Right Live Transcript Panel */}
      <aside className="flex w-full flex-col border-t border-[#DCE3E8] bg-white lg:w-[400px] lg:border-l lg:border-t-0 xl:w-[440px]">
        <div className="flex items-center justify-between border-b border-[#DCE3E8] px-5 py-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-[#18222B]">
            <MessageSquareText className="h-4 w-4 text-[#0F6E6E]" />
            Live Transcript
          </div>
          <span className="rounded-full bg-[#EDF1F4] px-2.5 py-0.5 font-mono text-[11px] text-[#566573] tabular-nums">
            {messages.length} msgs
          </span>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-5">
          {messages.length === 0 ? (
            <div className="flex h-full min-h-[220px] flex-col items-center justify-center text-center">
              <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-md border border-[#DCE3E8] bg-[#F6F8F9] text-[#566573]">
                <MessageSquareText className="h-5 w-5" />
              </div>
              <p className="text-sm font-medium text-[#18222B]">No transcript yet</p>
              <p className="mt-1 max-w-[230px] text-xs leading-relaxed text-[#566573]">
                Start a call to see your speech and {agentLabel}&apos;s replies stream here live.
              </p>
            </div>
          ) : (
            messages.map((msg) => {
              const isUser = msg.role === "user";
              return (
                <div
                  key={msg.id}
                  className={`flex gap-2.5 ${
                    isUser ? "flex-row-reverse" : "flex-row"
                  }`}
                >
                  <div
                    className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full border ${
                      isUser
                        ? "border-blue-500/30 bg-blue-500/15 text-blue-700"
                        : "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
                    }`}
                  >
                    {isUser ? <User className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
                  </div>
                  <div className={`max-w-[82%] ${isUser ? "items-end" : "items-start"} flex flex-col`}>
                    <div className="mb-1 flex items-center gap-2 text-[10px] font-medium uppercase tracking-wider text-[#566573]">
                      <span>{isUser ? "You" : agentLabel}</span>
                      {!msg.final && (
                        <span className="text-[#A66300]">transcribing…</span>
                      )}
                    </div>
                    <div
                      className={`rounded-md px-3.5 py-2.5 text-sm leading-relaxed whitespace-pre-wrap break-words ${
                        isUser
                          ? "rounded-tr-sm bg-[#0F6E6E] text-white"
                          : "rounded-tl-sm border border-[#DCE3E8] bg-[#EDF1F4] text-[#18222B]"
                      } ${!msg.final ? "italic opacity-70" : ""}`}
                    >
                      {msg.text}
                    </div>
                  </div>
                </div>
              );
            })
          )}
          <div ref={chatEndRef} />
        </div>
      </aside>

      <audio ref={botAudioRef} autoPlay className="hidden" />
    </div>
  );
}
