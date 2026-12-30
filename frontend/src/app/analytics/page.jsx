"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { RefreshCw } from "lucide-react";
import {
  apiFetch,
  formatDuration,
  formatRupees,
} from "@/lib/api";

function BarList({ title, subtitle, rows = [], valueFormatter = (v) => v, emptyText = "No data yet." }) {
  const maxVal = Math.max(1, ...rows.map((r) => r.value || 0));
  return (
    <section className="sheet flex flex-col">
      <div className="border-b border-[#DCE3E8] px-5 py-3.5">
        <h2 className="text-sm font-semibold text-[#18222B]">{title}</h2>
        {subtitle && <p className="mt-0.5 text-xs text-[#566573]">{subtitle}</p>}
      </div>
      <div className="space-y-3 p-5">
        {!rows.length ? (
          <p className="text-xs text-[#566573]">{emptyText}</p>
        ) : (
          rows.map((row) => {
            const pct = Math.max(0, Math.min(100, Math.round(((row.value || 0) / maxVal) * 100)));
            return (
              <div key={row.label} className="space-y-1">
                <div className="flex items-center justify-between gap-3 text-xs">
                  <span className="truncate font-medium capitalize text-[#18222B]">
                    {row.label}
                  </span>
                  <span className="shrink-0 font-mono text-[#566573] tabular-nums">
                    {valueFormatter(row.value, row)}
                  </span>
                </div>
                <div className="h-2 w-full rounded bg-[#EDF1F4]">
                  <div
                    className={`h-2 rounded ${row.barColor || "bg-[#0F6E6E]"}`}
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}

export default function AnalyticsPage() {
  const [sessions, setSessions] = useState([]);
  const [bookings, setBookings] = useState([]);
  const [callbacks, setCallbacks] = useState([]);
  const [directory, setDirectory] = useState({ doctors: [], departments: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [sess, bk, cb, dir] = await Promise.all([
        apiFetch("/api/sessions"),
        apiFetch("/api/bookings"),
        apiFetch("/api/callbacks"),
        apiFetch("/api/doctors"),
      ]);
      setSessions(Array.isArray(sess) ? sess : []);
      setBookings(Array.isArray(bk) ? bk : []);
      setCallbacks(Array.isArray(cb) ? cb : []);
      setDirectory(dir || { doctors: [], departments: [] });
    } catch (err) {
      setError(`Could not load analytics: ${err.message}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const metrics = useMemo(() => {
    const totalCalls = sessions.length;
    const totalSeconds = sessions.reduce((sum, s) => sum + Number(s.seconds || 0), 0);
    const totalRupees = sessions.reduce((sum, s) => sum + Number(s.total_rupees || 0), 0);
    const llmRupees = sessions.reduce((sum, s) => sum + Number(s.llm?.rupees || 0), 0);
    const ttsRupees = sessions.reduce((sum, s) => sum + Number(s.tts?.rupees || 0), 0);
    const sttRupees = sessions.reduce((sum, s) => sum + Number(s.stt?.rupees || 0), 0);
    const avgDuration = totalCalls ? totalSeconds / totalCalls : 0;
    const avgCost = totalCalls ? totalRupees / totalCalls : 0;
    const totalTurns = sessions.reduce((sum, s) => sum + Number(s.turn_count || 0), 0);
    const scheduledBookings = bookings.filter((b) => b.status === "Scheduled").length;
    const pendingCallbacks = callbacks.filter((c) => c.status === "pending").length;

    // Outcomes
    const outcomeCounts = {};
    for (const s of sessions) {
      const key = (s.outcome || "untagged").replaceAll("_", " ");
      outcomeCounts[key] = (outcomeCounts[key] || 0) + 1;
    }
    const outcomeRows = Object.entries(outcomeCounts)
      .sort((a, b) => b[1] - a[1])
      .map(([label, value]) => ({
        label,
        value,
        barColor:
          label === "abandoned"
            ? "bg-[#A82A2A]"
            : label === "callback requested"
              ? "bg-[#A66300]"
              : "bg-[#0F6E6E]",
      }));

    // Sentiments
    const sentimentCounts = {};
    for (const s of sessions) {
      if (!s.sentiment) continue;
      sentimentCounts[s.sentiment] = (sentimentCounts[s.sentiment] || 0) + 1;
    }
    const sentimentRows = Object.entries(sentimentCounts)
      .sort((a, b) => b[1] - a[1])
      .map(([label, value]) => ({
        label,
        value,
        barColor:
          label === "frustrated" || label === "urgent"
            ? "bg-[#A82A2A]"
            : label === "neutral"
              ? "bg-[#566573]"
              : "bg-[#0F6E6E]",
      }));

    // Cost by module
    const costRows = [
      { label: "LLM tokens", value: llmRupees, share: totalRupees ? (llmRupees / totalRupees) * 100 : 0 },
      { label: "Text to speech (TTS)", value: ttsRupees, share: totalRupees ? (ttsRupees / totalRupees) * 100 : 0 },
      { label: "Speech to text (STT)", value: sttRupees, share: totalRupees ? (sttRupees / totalRupees) * 100 : 0 },
    ].sort((a, b) => b.value - a.value);

    // Appointments by doctor
    const docRows = (directory.doctors || [])
      .map((d) => ({
        label: d.name,
        dept: d.department_name,
        value: Number(d.scheduled_appointments || 0),
        slots: Number(d.available_slots || 0),
      }))
      .sort((a, b) => b.value - a.value || b.slots - a.slots);

    // Daily call activity
    const byDay = {};
    for (const s of sessions) {
      if (!s.started_at) continue;
      const day = s.started_at.slice(0, 10);
      if (!byDay[day]) byDay[day] = { day, calls: 0, seconds: 0, cost: 0 };
      byDay[day].calls += 1;
      byDay[day].seconds += Number(s.seconds || 0);
      byDay[day].cost += Number(s.total_rupees || 0);
    }
    const dailyRows = Object.values(byDay).sort((a, b) => b.day.localeCompare(a.day)).slice(0, 14);

    return {
      totalCalls,
      totalTurns,
      avgDuration,
      totalRupees,
      avgCost,
      scheduledBookings,
      pendingCallbacks,
      outcomeRows,
      sentimentRows,
      costRows,
      docRows,
      dailyRows,
    };
  }, [sessions, bookings, callbacks, directory.doctors]);

  return (
    <div className="mx-auto max-w-[1440px] space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#18222B]">
            Analytics
          </h1>
          <p className="mt-1 text-sm text-[#566573]">
            Live call volume, outcomes, doctor load, and cost calculated directly from your recorded sessions.
          </p>
        </div>
        <button
          type="button"
          onClick={loadData}
          disabled={loading}
          className="btn-secondary"
        >
          <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="rounded border border-[#E6C5C5] bg-[#FDF5F5] px-4 py-3 text-sm text-[#A82A2A]">
          {error}
        </div>
      )}

      {/* Flat summary strip */}
      <div className="sheet grid grid-cols-2 divide-y divide-[#DCE3E8] sm:grid-cols-3 lg:grid-cols-6 lg:divide-x lg:divide-y-0">
        {[
          ["Total calls", metrics.totalCalls],
          ["Avg duration", formatDuration(metrics.avgDuration)],
          ["Total turns", metrics.totalTurns],
          ["Scheduled visits", metrics.scheduledBookings],
          ["Pending callbacks", metrics.pendingCallbacks],
          ["Total cost", `₹${metrics.totalRupees.toFixed(2)}`],
        ].map(([label, value]) => (
          <div key={label} className="px-4 py-3.5">
            <div className="text-xs text-[#566573]">{label}</div>
            <div className="mt-0.5 font-mono text-xl font-medium text-[#18222B] tabular-nums">
              {loading && !sessions.length ? "–" : value}
            </div>
          </div>
        ))}
      </div>

      {/* Breakdown Grid */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <BarList
          title="Call outcomes"
          subtitle="How recorded calls ended"
          rows={metrics.outcomeRows}
          valueFormatter={(v) => `${v} (${metrics.totalCalls ? Math.round((v / metrics.totalCalls) * 100) : 0}%)`}
          emptyText="No call outcomes recorded yet."
        />

        <BarList
          title="Cost breakdown by module"
          subtitle={`Average cost per call: ${formatRupees(metrics.avgCost)}`}
          rows={metrics.costRows}
          valueFormatter={(v, row) => `${formatRupees(v)} (${row.share.toFixed(0)}%)`}
          emptyText="No cost data yet."
        />

        <BarList
          title="Scheduled appointments by doctor"
          subtitle="Doctor workload from active bookings"
          rows={metrics.docRows}
          valueFormatter={(v, row) => `${v} booked · ${row.slots} free`}
          emptyText="No doctors added yet."
        />

        <BarList
          title="Caller sentiment"
          subtitle="Detected mood on completed calls"
          rows={metrics.sentimentRows}
          valueFormatter={(v) => `${v} calls`}
          emptyText="Sentiment appears after calls finish."
        />
      </div>

      {/* Daily call activity table */}
      <section className="sheet overflow-hidden">
        <div className="border-b border-[#DCE3E8] px-5 py-3.5">
          <h2 className="text-sm font-semibold text-[#18222B]">Daily call activity</h2>
          <p className="mt-0.5 text-xs text-[#566573]">Most recent 14 active days</p>
        </div>
        {!metrics.dailyRows.length ? (
          <p className="p-5 text-xs text-[#566573]">No calls recorded yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-[#DCE3E8] bg-[#F6F8F9] text-xs font-medium text-[#566573]">
                <tr>
                  <th className="px-5 py-2.5">Date</th>
                  <th className="px-4 py-2.5">Calls</th>
                  <th className="px-4 py-2.5">Total talk time</th>
                  <th className="px-5 py-2.5 text-right">Daily cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#EDF1F4]">
                {metrics.dailyRows.map((d) => (
                  <tr key={d.day}>
                    <td className="px-5 py-3 font-mono text-xs text-[#18222B]">{d.day}</td>
                    <td className="px-4 py-3 font-mono text-xs text-[#18222B] tabular-nums">{d.calls}</td>
                    <td className="px-4 py-3 font-mono text-xs text-[#566573] tabular-nums">
                      {formatDuration(d.seconds)}
                    </td>
                    <td className="px-5 py-3 text-right font-mono text-xs text-[#0F6E6E] tabular-nums">
                      {formatRupees(d.cost)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
