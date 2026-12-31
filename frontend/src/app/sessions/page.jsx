"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RefreshCw, Search, Check, X } from "lucide-react";
import {
  apiFetch,
  formatDuration,
  formatLocalTime,
  formatNumber,
  formatRupees,
  formatSeconds,
} from "@/lib/api";
import { useDebounce } from "@/lib/useDebounce";
import Pagination from "@/components/Pagination";

const SESSIONS_PAGE_SIZE = 20;

const LATENCY_STEPS = [
  ["end_to_end_ms", "End-to-end"],
  ["speech_start_to_audio_ms", "Speech to audio"],
  ["stt_ms", "STT"],
  ["turn_wait_ms", "Turn detect"],
  ["prev_turn_wait_ms", "Prev-turn wait"],
  ["llm_ttft_ms", "LLM TTFT"],
  ["llm_ms", "LLM total"],
  ["tools_ms", "Tools"],
  ["tts_ms", "TTS"],
  ["total_ms", "Answer ready"],
];

function UsageTable({ usage }) {
  const models = (usage.models || []).map((m) => `${m.model} ${m.requests}×`).join(", ");
  const cached = usage.llm_cached_tokens
    ? ` (${formatNumber(usage.llm_cached_tokens)} cached)`
    : "";

  return (
    <div className="overflow-x-auto rounded border border-[#DCE3E8]">
      <table className="w-full text-left text-xs">
        <thead className="border-b border-[#DCE3E8] bg-[#F6F8F9] text-[#566573]">
          <tr>
            <th className="px-3 py-2 font-medium">Module</th>
            <th className="px-3 py-2 font-medium">Usage</th>
            <th className="px-3 py-2 text-right font-medium">Cost</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#EDF1F4] text-[#18222B]">
          <tr>
            <td className="px-3 py-2 font-medium">LLM</td>
            <td className="px-3 py-2 font-mono text-[11px] text-[#566573]">
              {formatNumber(usage.llm_input_tokens)} in{cached} ·{" "}
              {formatNumber(usage.llm_output_tokens)} out ·{" "}
              {formatNumber(usage.llm_requests)} req{models ? ` (${models})` : ""}
            </td>
            <td className="px-3 py-2 text-right font-mono tabular-nums">
              {formatRupees(usage.llm_rupees)}
            </td>
          </tr>
          <tr>
            <td className="px-3 py-2 font-medium">TTS</td>
            <td className="px-3 py-2 font-mono text-[11px] text-[#566573]">
              {formatNumber(usage.tts_characters)} characters
            </td>
            <td className="px-3 py-2 text-right font-mono tabular-nums">
              {formatRupees(usage.tts_rupees)}
            </td>
          </tr>
          <tr>
            <td className="px-3 py-2 font-medium">STT</td>
            <td className="px-3 py-2 font-mono text-[11px] text-[#566573]">
              {(usage.stt_seconds || 0).toFixed(1)}s audio ·{" "}
              {formatNumber(usage.stt_characters)} chars
            </td>
            <td className="px-3 py-2 text-right font-mono tabular-nums">
              {formatRupees(usage.stt_rupees)}
            </td>
          </tr>
          <tr className="bg-[#F6F8F9] font-medium">
            <td className="px-3 py-2">Total</td>
            <td className="px-3 py-2 text-[#566573]">LLM + TTS + STT</td>
            <td className="px-3 py-2 text-right font-mono text-[#0F6E6E] tabular-nums">
              {formatRupees(usage.total_rupees)}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}

function LatencyStrip({ times = {}, title }) {
  return (
    <div className="space-y-1.5">
      <div className="text-xs font-medium text-[#566573]">{title}</div>
      <div className="flex flex-wrap gap-1.5">
        {LATENCY_STEPS.map(([key, label]) => {
          const val = times[key];
          const isMain = key === "end_to_end_ms" || key === "speech_start_to_audio_ms";
          return (
            <div
              key={key}
              className={`rounded border px-2 py-1 ${
                isMain
                  ? "border-[#B8DADA] bg-[#EBF4F4]"
                  : "border-[#DCE3E8] bg-[#F6F8F9]"
              }`}
            >
              <div className="text-[10px] text-[#566573]">{label}</div>
              <div
                className={`font-mono text-xs font-medium tabular-nums ${
                  isMain ? "text-[#0F6E6E]" : "text-[#18222B]"
                }`}
              >
                {val == null ? "–" : formatSeconds(val)}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function SessionsPage() {
  const [sessions, setSessions] = useState([]);
  const [totalSessions, setTotalSessions] = useState(0);
  const [page, setPage] = useState(1);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [query, setQuery] = useState("");
  const debouncedQuery = useDebounce(query, 180);
  const detailAbortRef = useRef(null);

  const openSession = useCallback(async (id) => {
    if (!id) return;
    // Cancel any outdated in-flight call-detail request when switching calls quickly.
    if (detailAbortRef.current) {
      detailAbortRef.current.abort();
    }
    const controller = new AbortController();
    detailAbortRef.current = controller;

    setSelectedId(id);
    setLoadingDetail(true);
    setDetailError("");
    try {
      const data = await apiFetch(`/api/sessions/${id}`, { signal: controller.signal });
      if (detailAbortRef.current === controller) {
        setDetail(data);
      }
    } catch (err) {
      if (err?.name === "AbortError") return;
      setDetail(null);
      setDetailError(`Could not load call #${id}: ${err.message}`);
    } finally {
      if (detailAbortRef.current === controller) {
        setLoadingDetail(false);
      }
    }
  }, []);

  const loadList = useCallback(async (targetPage = 1) => {
    setLoadingList(true);
    setError("");
    const offset = (targetPage - 1) * SESSIONS_PAGE_SIZE;
    try {
      const data = await apiFetch(
        `/api/sessions?limit=${SESSIONS_PAGE_SIZE}&offset=${offset}&paginated=true`,
      );
      const list = Array.isArray(data?.items)
        ? data.items
        : Array.isArray(data)
          ? data
          : [];
      const total = typeof data?.total === "number" ? data.total : list.length;
      setSessions(list);
      setTotalSessions(total);
      setPage(targetPage);
      if (list.length > 0) {
        openSession(list[0].id);
      } else {
        setSelectedId(null);
        setDetail(null);
      }
    } catch (err) {
      setError(`Could not load call logs: ${err.message}`);
    } finally {
      setLoadingList(false);
    }
  }, [openSession]);

  useEffect(() => {
    loadList(1);
  }, [loadList]);

  const filtered = useMemo(() => {
    const q = debouncedQuery.trim().toLowerCase();
    if (!q) return sessions;
    return sessions.filter((s) => {
      return (
        String(s.id).includes(q) ||
        (s.outcome || "").toLowerCase().includes(q) ||
        (s.caller_id || "").toLowerCase().includes(q) ||
        (s.summary || "").toLowerCase().includes(q)
      );
    });
  }, [sessions, debouncedQuery]);

  return (
    <div className="mx-auto flex max-w-[1440px] flex-col space-y-4 p-4 sm:p-6 lg:h-full lg:overflow-hidden">
      <div className="flex shrink-0 flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#18222B]">
            Call logs
          </h1>
          <p className="mt-1 text-sm text-[#566573]">
            Review transcripts, tool calls, latency steps, and per-call cost.
          </p>
        </div>
        <button
          type="button"
          onClick={() => loadList(page)}
          disabled={loadingList}
          className="btn-secondary"
        >
          <RefreshCw className={`h-4 w-4 ${loadingList ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="shrink-0 rounded border border-[#E6C5C5] bg-[#FDF5F5] px-4 py-3 text-sm text-[#A82A2A]">
          {error}
        </div>
      )}

      <div className="sheet grid grid-cols-1 divide-y divide-[#DCE3E8] lg:min-h-0 lg:flex-1 lg:grid-cols-12 lg:divide-x lg:divide-y-0 lg:overflow-hidden">
        {/* Left: Call list (independent scroll) */}
        <section className="flex flex-col lg:col-span-4 lg:min-h-0 lg:overflow-hidden">
          <div className="shrink-0 border-b border-[#DCE3E8] p-3">
            <div className="relative flex items-center">
              <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-[#8A98A5]" />
              <input
                className="w-full rounded border border-[#DCE3E8] bg-[#F6F8F9] py-1.5 pl-8 pr-3 text-xs text-[#18222B] placeholder-[#8A98A5] outline-none focus:border-[#0F6E6E] focus:bg-white"
                placeholder="Filter by ID, outcome, or caller"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
          </div>

          <div className="max-h-[520px] flex-1 divide-y divide-[#EDF1F4] overflow-y-auto lg:max-h-none">
            {loadingList && !sessions.length ? (
              <div className="animate-pulse space-y-2 p-3">
                {[0, 1, 2, 3, 4, 5].map((i) => (
                  <div key={i} className="h-12 rounded bg-[#EDF1F4]" />
                ))}
              </div>
            ) : !filtered.length ? (
              <p className="px-4 py-8 text-xs text-[#566573]">No matching calls found.</p>
            ) : (
              filtered.map((session) => {
                const isSelected = selectedId === session.id;
                return (
                  <button
                    key={session.id}
                    type="button"
                    onClick={() => openSession(session.id)}
                    className={`flex w-full items-start justify-between gap-3 border-l-[3px] px-4 py-3 text-left transition-colors ${
                      isSelected
                        ? "border-[#0F6E6E] bg-[#EBF4F4]"
                        : "border-transparent hover:bg-[#F6F8F9]"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-medium text-[#0F6E6E]">
                          #{session.id}
                        </span>
                        <span className="text-xs font-medium text-[#18222B]">
                          {formatLocalTime(session.started_at)}
                        </span>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-[#566573]">
                        <span>{session.turn_count || 0} turns</span>
                        {session.ended_at ? (
                          <span className="font-mono tabular-nums">
                            {formatDuration(session.seconds)}
                          </span>
                        ) : (
                          <span className="rounded bg-[#EBF4F4] px-1.5 py-0.5 text-[#0F6E6E]">
                            Live
                          </span>
                        )}
                        {session.outcome && (
                          <span className="rounded border border-[#DCE3E8] bg-white px-1.5 py-0.5 capitalize text-[#18222B]">
                            {session.outcome.replaceAll("_", " ")}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="shrink-0 font-mono text-xs font-medium text-[#18222B] tabular-nums">
                      {formatRupees(session.total_rupees)}
                    </div>
                  </button>
                );
              })
            )}
          </div>
          <Pagination
            page={page}
            pageSize={SESSIONS_PAGE_SIZE}
            total={totalSessions}
            onPageChange={(next) => loadList(next)}
            disabled={loadingList}
            compact
          />
        </section>

        {/* Right: Call Detail & Transcript (independent scroll) */}
        <section className="flex flex-col lg:col-span-8 lg:min-h-0 lg:overflow-y-auto">
          {loadingDetail ? (
            <div className="animate-pulse space-y-4 p-6">
              <div className="h-6 w-40 rounded bg-[#E6ECEF]" />
              <div className="h-14 rounded bg-[#EDF1F4]" />
              <div className="h-24 rounded bg-[#EDF1F4]" />
              <div className="h-40 rounded bg-[#EDF1F4]" />
            </div>
          ) : detailError ? (
            <div className="p-6 text-sm text-[#A82A2A]">{detailError}</div>
          ) : !detail ? (
            <p className="p-6 text-sm text-[#566573]">
              Select a call on the left to inspect its transcript and timing.
            </p>
          ) : (
            <div className="space-y-5 p-5">
              {/* Header */}
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#DCE3E8] pb-4">
                <div>
                  <h2 className="text-lg font-semibold text-[#18222B]">
                    Call #{detail.id}
                  </h2>
                  <p className="mt-0.5 text-xs text-[#566573]">
                    Started {formatLocalTime(detail.started_at)} ·{" "}
                    {detail.ended_at ? "Duration" : "Elapsed"}{" "}
                    <span className="font-mono text-[#18222B]">
                      {formatDuration(detail.seconds)}
                    </span>{" "}
                    · {detail.turn_count || 0} responses
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  {detail.outcome && (
                    <span className="rounded border border-[#B8DADA] bg-[#EBF4F4] px-2 py-0.5 font-medium capitalize text-[#0F6E6E]">
                      {detail.outcome.replaceAll("_", " ")}
                    </span>
                  )}
                  {detail.sentiment && (
                    <span className="rounded border border-[#DCE3E8] bg-[#F6F8F9] px-2 py-0.5 capitalize text-[#566573]">
                      {detail.sentiment}
                    </span>
                  )}
                </div>
              </div>

              {detail.summary && (
                <div className="rounded border border-[#DCE3E8] bg-[#F6F8F9] px-4 py-3 text-sm text-[#18222B]">
                  {detail.summary}
                </div>
              )}

              <LatencyStrip
                times={detail.average_latency_ms || {}}
                title="Average latency per answer"
              />

              <UsageTable
                usage={{
                  llm_requests: detail.llm_requests || 0,
                  llm_input_tokens: detail.llm?.input_tokens || 0,
                  llm_cached_tokens: detail.llm?.cached_tokens || 0,
                  llm_output_tokens: detail.llm?.output_tokens || 0,
                  llm_rupees: detail.llm?.rupees || 0,
                  tts_characters: detail.tts?.characters || 0,
                  tts_rupees: detail.tts?.rupees || 0,
                  stt_seconds: detail.stt?.seconds_sent || 0,
                  stt_characters: detail.stt_characters || 0,
                  stt_rupees: detail.stt?.rupees || 0,
                  total_rupees: detail.total_rupees || 0,
                  models: [],
                }}
              />

              {/* Turns */}
              <div className="space-y-3 border-t border-[#DCE3E8] pt-4">
                <h3 className="text-sm font-semibold text-[#18222B]">
                  Transcript ({detail.turns?.length || 0})
                </h3>
                {(detail.turns || []).length === 0 ? (
                  <p className="text-xs text-[#566573]">No transcript turns recorded for this call.</p>
                ) : (
                  detail.turns.map((turn, idx) => (
                    <div
                      key={idx}
                      className="space-y-2.5 rounded border border-[#DCE3E8] p-4"
                    >
                      {turn.user_text && (
                        <div>
                          <div className="text-xs font-medium text-[#566573]">
                            Caller{turn.language ? ` (${turn.language})` : ""}
                          </div>
                          <p className="mt-0.5 text-sm text-[#18222B]">{turn.user_text}</p>
                        </div>
                      )}

                      <div>
                        <div className="flex items-center gap-2 text-xs font-medium text-[#0F6E6E]">
                          <span>
                            {turn.kind === "greeting" ? "Receptionist (greeting)" : "Receptionist"}
                          </span>
                          {turn.kind === "interrupted" && (
                            <span className="rounded border border-[#E5C99A] bg-[#FDF6E9] px-1.5 py-0.5 text-[10px] text-[#A66300]">
                              Interrupted
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 text-sm text-[#18222B]">
                          {turn.filler && (
                            <span className="mr-1 italic text-[#566573]">{turn.filler}</span>
                          )}
                          {turn.reply || "(no answer)"}
                        </p>
                      </div>

                      {turn.kind === "greeting" ? (
                        <div className="border-t border-[#EDF1F4] pt-2 text-xs text-[#566573]">
                          Played from cached greeting audio · no model request · ₹0
                        </div>
                      ) : (
                        <div className="space-y-2.5 border-t border-[#EDF1F4] pt-2.5">
                          <LatencyStrip times={turn} title="Turn latency" />
                          <div className="flex flex-wrap items-center gap-1.5 text-xs">
                            <span className="text-[#566573]">Tools:</span>
                            {!(turn.tools || []).length ? (
                              <span className="text-[#566573]">none</span>
                            ) : (
                              turn.tools.map((tool, tIdx) => (
                                <span
                                  key={tIdx}
                                  title={tool.arguments}
                                  className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[11px] ${
                                    tool.ok
                                      ? "border-[#DCE3E8] bg-[#F6F8F9] text-[#18222B]"
                                      : "border-[#E6C5C5] bg-[#FDF5F5] text-[#A82A2A]"
                                  }`}
                                >
                                  {tool.name} · {tool.ms}ms
                                  {tool.ok ? (
                                    <Check className="h-3 w-3 text-[#0F6E6E]" />
                                  ) : (
                                    <X className="h-3 w-3 text-[#A82A2A]" />
                                  )}
                                </span>
                              ))
                            )}
                          </div>
                          <UsageTable usage={turn} />
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
