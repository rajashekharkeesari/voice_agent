"use client";

import { useCallback, useEffect, useState } from "react";
import { Play, Pause, Trash2, History, Plus } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

const CHANNEL_LABEL = {
  whatsapp: "WhatsApp",
  voice: "Voice Call",
  both: "WhatsApp + Voice",
};

export default function OutboundCampaignsPanel({ agent }) {
  const { toast } = useToast();
  const [campaigns, setCampaigns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);

  // Create form
  const [name, setName] = useState("Upcoming visit reminders");
  const [channel, setChannel] = useState("whatsapp");
  const [daysAhead, setDaysAhead] = useState("1");
  const [cronTime, setCronTime] = useState("09:00");
  const [template, setTemplate] = useState("");
  const [saving, setSaving] = useState(false);

  // Logs drawer
  const [logsFor, setLogsFor] = useState(null);
  const [logs, setLogs] = useState([]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await apiFetch("/api/campaigns");
      setCampaigns(Array.isArray(data) ? data : []);
    } catch {
      setCampaigns([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!agent?.id) {
      toast("Select an active agent first.", "error");
      return;
    }
    setSaving(true);
    try {
      await apiFetch("/api/campaigns", {
        method: "POST",
        body: JSON.stringify({
          agent_id: agent.id,
          name: name.trim(),
          channel,
          days_ahead: Number(daysAhead),
          cron_time: cronTime,
          enabled: true,
          message_template: template.trim(),
        }),
      });
      setShowForm(false);
      setTemplate("");
      toast("Reminder campaign created.", "success");
      await load();
    } catch (err) {
      toast(`Could not create campaign: ${err.message}`, "error");
    } finally {
      setSaving(false);
    }
  };

  const toggleEnabled = async (c) => {
    try {
      await apiFetch(`/api/campaigns/${c.id}`, {
        method: "PUT",
        body: JSON.stringify({ enabled: !c.enabled }),
      });
      await load();
    } catch (err) {
      toast(`Update failed: ${err.message}`, "error");
    }
  };

  const runNow = async (c) => {
    try {
      const res = await apiFetch(`/api/campaigns/${c.id}/run`, { method: "POST" });
      toast(`Campaign ran: ${res.count} delivery attempt(s) across ${res.targets} upcoming booking(s).`, "success");
      await load();
      if (logsFor === c.id) {
        const l = await apiFetch(`/api/campaigns/${c.id}/logs`);
        setLogs(Array.isArray(l) ? l : []);
      }
    } catch (err) {
      toast(`Run failed: ${err.message}`, "error");
    }
  };

  const changeChannel = async (c, nextChannel) => {
    try {
      await apiFetch(`/api/campaigns/${c.id}`, {
        method: "PUT",
        body: JSON.stringify({ channel: nextChannel }),
      });
      toast(`Channel switched to ${CHANNEL_LABEL[nextChannel]}.`, "success");
      await load();
    } catch (err) {
      toast(`Update failed: ${err.message}`, "error");
    }
  };

  const remove = async (id) => {
    try {
      await apiFetch(`/api/campaigns/${id}`, { method: "DELETE" });
      if (logsFor === id) setLogsFor(null);
      await load();
    } catch (err) {
      toast(`Delete failed: ${err.message}`, "error");
    }
  };

  const openLogs = async (id) => {
    if (logsFor === id) {
      setLogsFor(null);
      return;
    }
    try {
      const data = await apiFetch(`/api/campaigns/${id}/logs`);
      setLogs(Array.isArray(data) ? data : []);
      setLogsFor(id);
    } catch {
      setLogs([]);
      setLogsFor(id);
    }
  };

  return (
    <section className="sheet space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#DCE3E8] pb-3">
        <div>
          <h2 className="text-base font-semibold text-[#18222B]">
            Outbound reminder campaigns &amp; cron jobs
          </h2>
          <p className="mt-0.5 text-xs text-[#566573]">
            Automatically remind callers about hospital appointments, clinic visits, salon bookings, or real estate site visits via WhatsApp, Voice Call, or both.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowForm((v) => !v)}
          className="btn-primary inline-flex items-center gap-1 text-xs"
        >
          <Plus className="h-3.5 w-3.5" /> New campaign
        </button>
      </div>

      {showForm && (
        <form onSubmit={handleCreate} className="space-y-3 rounded border border-[#B8DADA] bg-[#F7FAFA] p-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
            <div className="sm:col-span-2">
              <label className="mb-1 block text-xs font-medium text-[#18222B]">Campaign name</label>
              <input
                className="input-field text-xs"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Tomorrow visit reminders"
                required
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">Channel</label>
              <select className="input-field text-xs" value={channel} onChange={(e) => setChannel(e.target.value)}>
                <option value="whatsapp">WhatsApp</option>
                <option value="voice">Voice Call</option>
                <option value="both">Both (WhatsApp + Voice)</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">Daily time (IST)</label>
              <input
                type="time"
                className="input-field text-xs"
                value={cronTime}
                onChange={(e) => setCronTime(e.target.value)}
                required
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">Send before</label>
              <select className="input-field text-xs" value={daysAhead} onChange={(e) => setDaysAhead(e.target.value)}>
                <option value="0">Same day</option>
                <option value="1">1 day before</option>
                <option value="2">2 days before</option>
                <option value="3">3 days before</option>
              </select>
            </div>
            <div className="sm:col-span-3">
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Custom message (optional)
              </label>
              <input
                className="input-field text-xs"
                value={template}
                onChange={(e) => setTemplate(e.target.value)}
                placeholder="Hi {contact_name}, reminder for your {booking_label} with {resource_name} at {business_name} on {when_text}."
              />
            </div>
          </div>

          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setShowForm(false)} className="btn-secondary text-xs">
              Cancel
            </button>
            <button type="submit" disabled={saving} className="btn-primary text-xs">
              {saving ? "Saving…" : "Save campaign"}
            </button>
          </div>
        </form>
      )}

      {loading ? (
        <p className="py-4 text-center text-xs text-[#566573]">Loading campaigns…</p>
      ) : campaigns.length === 0 ? (
        <p className="py-4 text-center text-xs text-[#566573]">
          No reminder campaigns yet. Click <strong>+ New campaign</strong> to schedule WhatsApp or Voice reminders.
        </p>
      ) : (
        <div className="space-y-3">
          {campaigns.map((c) => (
            <div key={c.id} className="rounded-lg border border-[#DCE3E8] bg-[#F8FAFB] p-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-[#18222B]">{c.name}</span>
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[11px] font-medium ${
                        c.enabled
                          ? "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
                          : "border-[#DCE3E8] bg-white text-[#566573]"
                      }`}
                    >
                      {c.enabled ? "Active" : "Paused"}
                    </span>
                  </div>
                  <div className="mt-1 text-[#566573]">
                    Daily at {c.cron_time} IST · {c.days_ahead === 0 ? "Same day" : `${c.days_ahead}d before`}
                    {c.last_run_at ? ` · Last run: ${c.last_run_count} sent (${c.last_run_status})` : " · Never run yet"}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <select
                    className="input-field py-1 text-xs"
                    value={c.channel}
                    onChange={(e) => changeChannel(c, e.target.value)}
                    title="Reminder channel"
                  >
                    <option value="whatsapp">WhatsApp</option>
                    <option value="voice">Voice Call</option>
                    <option value="both">Both</option>
                  </select>
                  <button type="button" onClick={() => runNow(c)} className="btn-secondary inline-flex items-center gap-1 py-1 text-xs">
                    <Play className="h-3 w-3" /> Run now
                  </button>
                  <button type="button" onClick={() => toggleEnabled(c)} className="btn-secondary inline-flex items-center gap-1 py-1 text-xs">
                    {c.enabled ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
                    {c.enabled ? "Pause" : "Resume"}
                  </button>
                  <button type="button" onClick={() => openLogs(c.id)} className="btn-secondary inline-flex items-center gap-1 py-1 text-xs">
                    <History className="h-3 w-3" /> Logs
                  </button>
                  <button type="button" onClick={() => remove(c.id)} className="text-[#566573] hover:text-[#A82A2A]" title="Delete campaign">
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              {logsFor === c.id && (
                <div className="mt-3 rounded border border-[#DCE3E8] bg-white p-2.5">
                  {logs.length === 0 ? (
                    <p className="text-[#566573]">No delivery logs yet for this campaign.</p>
                  ) : (
                    <div className="max-h-48 space-y-1.5 overflow-y-auto">
                      {logs.map((l) => (
                        <div key={l.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-[#F0F4F7] pb-1 last:border-0">
                          <span>
                            <strong>{l.recipient_name || "Caller"}</strong> ({l.recipient_phone}) · {CHANNEL_LABEL[l.channel] || l.channel}
                          </span>
                          <span className={l.status === "failed" ? "text-[#A82A2A]" : "text-[#0F6E6E]"}>
                            {l.status} {l.detail ? `(${l.detail})` : ""}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <div className="rounded border border-[#DCE3E8] bg-[#F6F8F9] p-3 text-[11px] text-[#566573]">
        <strong className="text-[#18222B]">Cron schedule (EC2):</strong>{" "}
        <code className="font-mono">
          0 * * * * cd ~/voice_agent &amp;&amp; docker compose exec -T backend python -m backend.services.outbound_campaigns
        </code>
      </div>
    </section>
  );
}
