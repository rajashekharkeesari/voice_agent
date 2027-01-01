"use client";

import { useCallback, useEffect, useState } from "react";
import { Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

export default function ChannelNumbersPanel({ agent }) {
  const { toast } = useToast();
  const [rows, setRows] = useState([]);
  const [channel, setChannel] = useState("phone");
  const [number, setNumber] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await apiFetch("/api/channel-numbers");
      setRows(Array.isArray(data) ? data : []);
    } catch {
      setRows([]);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (!agent) {
    return <p className="py-8 text-center text-xs text-[#566573]">Select an agent to map inbound numbers.</p>;
  }

  const handleAdd = async (e) => {
    e.preventDefault();
    setSaving(true);
    try {
      await apiFetch("/api/channel-numbers", {
        method: "POST",
        body: JSON.stringify({ agent_id: agent.id, channel, number }),
      });
      setNumber("");
      toast("Number mapped to agent.", "success");
      await load();
    } catch (err) {
      toast(`Could not map number: ${err.message}`, "error");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id) => {
    try {
      await apiFetch(`/api/channel-numbers/${id}`, { method: "DELETE" });
      toast("Mapping removed.", "success");
      await load();
    } catch (err) {
      toast(`Could not remove mapping: ${err.message}`, "error");
    }
  };

  const visible = rows.filter((r) => r.agent_id === agent.id);

  return (
    <div className="space-y-4">
      <form onSubmit={handleAdd} className="grid grid-cols-1 gap-2 rounded border border-[#DCE3E8] bg-[#F6F8F9] p-4 sm:grid-cols-4">
        <select className="input-field" value={channel} onChange={(e) => setChannel(e.target.value)}>
          <option value="phone">Phone</option>
          <option value="sip">SIP</option>
          <option value="whatsapp">WhatsApp</option>
        </select>
        <input
          className="input-field sm:col-span-2"
          placeholder="Number (e.g. +919876543210)"
          value={number}
          onChange={(e) => setNumber(e.target.value)}
          required
        />
        <button type="submit" disabled={saving} className="btn-primary text-xs">
          {saving ? "Saving…" : "Map number"}
        </button>
      </form>

      {visible.length === 0 ? (
        <p className="py-6 text-center text-xs text-[#566573]">No numbers mapped to {agent.agent_name} yet.</p>
      ) : (
        <div className="space-y-2">
          {visible.map((row) => (
            <div key={row.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-[#DCE3E8] bg-white px-3 py-2 text-xs">
              <span>
                <span className="mr-2 rounded border border-[#B8DADA] bg-[#EEF6F6] px-1.5 py-0.5 text-[10px] font-medium uppercase text-[#0F6E6E]">
                  {row.channel}
                </span>
                <strong>{row.number}</strong>
              </span>
              <button type="button" onClick={() => handleDelete(row.id)} className="text-[#566573] hover:text-[#A82A2A]">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
