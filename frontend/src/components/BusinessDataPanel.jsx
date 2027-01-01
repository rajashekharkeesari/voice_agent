"use client";

import { useCallback, useEffect, useState } from "react";
import { Trash2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

export default function BusinessDataPanel({ agent }) {
  const { toast } = useToast();
  const [tab, setTab] = useState("resources"); // resources | services | slots | catalog
  const [resources, setResources] = useState([]);
  const [services, setServices] = useState([]);
  const [slots, setSlots] = useState([]);
  const [catalog, setCatalog] = useState([]);

  // Forms
  const [resName, setResName] = useState("");
  const [resType, setResType] = useState("staff");
  const [svcName, setSvcName] = useState("");
  const [svcDur, setSvcDur] = useState(30);
  const [svcPrice, setSvcPrice] = useState(0);
  const [slotResId, setSlotResId] = useState("");
  const [slotDate, setSlotDate] = useState("");
  const [slotStart, setSlotStart] = useState("10:00");
  const [slotEnd, setSlotEnd] = useState("10:30");
  const [catTitle, setCatTitle] = useState("");
  const [catLocality, setCatLocality] = useState("");
  const [catCategory, setCatCategory] = useState("");
  const [catPrice, setCatPrice] = useState(0);
  const [catDesc, setCatDesc] = useState("");

  const loadAll = useCallback(async () => {
    if (!agent?.id) return;
    try {
      const [r, s, sl, c] = await Promise.all([
        apiFetch(`/api/agents/${agent.id}/resources`),
        apiFetch(`/api/agents/${agent.id}/services`),
        apiFetch(`/api/agents/${agent.id}/slots`),
        apiFetch(`/api/agents/${agent.id}/catalog`),
      ]);
      setResources(r);
      setServices(s);
      setSlots(sl);
      setCatalog(c);
      if (r.length && !slotResId) setSlotResId(String(r[0].id));
    } catch {
      // ignore if empty
    }
  }, [agent?.id, slotResId]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  if (!agent) {
    return <p className="py-8 text-center text-xs text-[#566573]">Select an agent to manage its business data.</p>;
  }

  const addResource = async (e) => {
    e.preventDefault();
    try {
      await apiFetch(`/api/agents/${agent.id}/resources`, {
        method: "POST",
        body: JSON.stringify({ name: resName, resource_type: resType }),
      });
      setResName("");
      toast("Resource added.", "success");
      await loadAll();
    } catch (err) {
      toast(`Could not add resource: ${err.message}`, "error");
    }
  };

  const addService = async (e) => {
    e.preventDefault();
    try {
      await apiFetch(`/api/agents/${agent.id}/services`, {
        method: "POST",
        body: JSON.stringify({ name: svcName, duration_minutes: Number(svcDur) || 30, price: Number(svcPrice) || 0 }),
      });
      setSvcName("");
      toast("Service added.", "success");
      await loadAll();
    } catch (err) {
      toast(`Could not add service: ${err.message}`, "error");
    }
  };

  const addSlot = async (e) => {
    e.preventDefault();
    try {
      await apiFetch(`/api/agents/${agent.id}/slots`, {
        method: "POST",
        body: JSON.stringify({
          resource_id: Number(slotResId),
          date: slotDate,
          start_time: slotStart,
          end_time: slotEnd,
        }),
      });
      toast("Slot added.", "success");
      await loadAll();
    } catch (err) {
      toast(`Could not add slot: ${err.message}`, "error");
    }
  };

  const addCatalog = async (e) => {
    e.preventDefault();
    try {
      await apiFetch(`/api/agents/${agent.id}/catalog`, {
        method: "POST",
        body: JSON.stringify({
          title: catTitle,
          locality: catLocality,
          category: catCategory,
          price: Number(catPrice) || 0,
          description: catDesc,
        }),
      });
      setCatTitle("");
      setCatLocality("");
      setCatCategory("");
      setCatDesc("");
      toast("Catalog item added.", "success");
      await loadAll();
    } catch (err) {
      toast(`Could not add catalog item: ${err.message}`, "error");
    }
  };

  const del = async (kind, id) => {
    try {
      await apiFetch(`/api/agents/${agent.id}/${kind}/${id}`, { method: "DELETE" });
      await loadAll();
    } catch (err) {
      toast(`Delete failed: ${err.message}`, "error");
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        {[
          ["resources", `Resources (${resources.length})`],
          ["services", `Services (${services.length})`],
          ["slots", `Slots (${slots.length})`],
          ["catalog", `Catalog (${catalog.length})`],
        ].map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setTab(k)}
            className={`rounded border px-3 py-1 text-xs font-medium ${
              tab === k
                ? "border-[#0F6E6E] bg-[#EEF6F6] text-[#0F6E6E]"
                : "border-[#DCE3E8] bg-white text-[#566573]"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "resources" && (
        <div className="space-y-3">
          <form onSubmit={addResource} className="grid grid-cols-1 gap-2 rounded border border-[#DCE3E8] bg-[#F6F8F9] p-3 sm:grid-cols-3">
            <input className="input-field sm:col-span-2" placeholder="Name (e.g. Riya, Room 2)" value={resName} onChange={(e) => setResName(e.target.value)} required />
            <div className="flex flex-col gap-2 sm:flex-row">
              <select className="input-field" value={resType} onChange={(e) => setResType(e.target.value)}>
                <option value="staff">Staff</option>
                <option value="room">Room</option>
                <option value="listing">Listing</option>
              </select>
              <button type="submit" className="btn-primary shrink-0 px-3 text-xs">Add</button>
            </div>
          </form>
          {resources.map((r) => (
            <div key={r.id} className="flex items-center justify-between rounded border border-[#DCE3E8] bg-white px-3 py-2 text-xs">
              <span><strong>{r.name}</strong> <span className="text-[#566573]">· {r.resource_type} · #{r.id}</span></span>
              <button type="button" onClick={() => del("resources", r.id)} className="text-[#566573] hover:text-[#A82A2A]"><Trash2 className="h-3.5 w-3.5" /></button>
            </div>
          ))}
        </div>
      )}

      {tab === "services" && (
        <div className="space-y-3">
          <form onSubmit={addService} className="grid grid-cols-1 gap-2 rounded border border-[#DCE3E8] bg-[#F6F8F9] p-3 sm:grid-cols-4">
            <input className="input-field sm:col-span-2" placeholder="Service (e.g. Haircut)" value={svcName} onChange={(e) => setSvcName(e.target.value)} required />
            <input type="number" className="input-field" placeholder="Minutes" value={svcDur} onChange={(e) => setSvcDur(e.target.value)} />
            <div className="flex flex-col gap-2 sm:flex-row">
              <input type="number" className="input-field" placeholder="Price" value={svcPrice} onChange={(e) => setSvcPrice(e.target.value)} />
              <button type="submit" className="btn-primary shrink-0 px-3 text-xs">Add</button>
            </div>
          </form>
          {services.map((s) => (
            <div key={s.id} className="flex items-center justify-between rounded border border-[#DCE3E8] bg-white px-3 py-2 text-xs">
              <span><strong>{s.name}</strong> <span className="text-[#566573]">· {s.duration_minutes}m · ₹{s.price}</span></span>
              <button type="button" onClick={() => del("services", s.id)} className="text-[#566573] hover:text-[#A82A2A]"><Trash2 className="h-3.5 w-3.5" /></button>
            </div>
          ))}
        </div>
      )}

      {tab === "slots" && (
        <div className="space-y-3">
          <form onSubmit={addSlot} className="grid grid-cols-1 gap-2 rounded border border-[#DCE3E8] bg-[#F6F8F9] p-3 sm:grid-cols-5">
            <select className="input-field" value={slotResId} onChange={(e) => setSlotResId(e.target.value)} required>
              <option value="">Resource…</option>
              {resources.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
            <input type="date" className="input-field" value={slotDate} onChange={(e) => setSlotDate(e.target.value)} required />
            <input type="time" className="input-field" value={slotStart} onChange={(e) => setSlotStart(e.target.value)} required />
            <input type="time" className="input-field" value={slotEnd} onChange={(e) => setSlotEnd(e.target.value)} required />
            <button type="submit" className="btn-primary text-xs">Add slot</button>
          </form>
          {slots.map((sl) => (
            <div key={sl.id} className="flex items-center justify-between rounded border border-[#DCE3E8] bg-white px-3 py-2 text-xs">
              <span><strong>{sl.date}</strong> {sl.start_time}–{sl.end_time} <span className="text-[#566573]">· res #{sl.resource_id} · {sl.status}</span></span>
              <button type="button" onClick={() => del("slots", sl.id)} className="text-[#566573] hover:text-[#A82A2A]"><Trash2 className="h-3.5 w-3.5" /></button>
            </div>
          ))}
        </div>
      )}

      {tab === "catalog" && (
        <div className="space-y-3">
          <form onSubmit={addCatalog} className="space-y-2 rounded border border-[#DCE3E8] bg-[#F6F8F9] p-3">
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
              <input className="input-field sm:col-span-2" placeholder="Title (e.g. Greenview 3 BHK)" value={catTitle} onChange={(e) => setCatTitle(e.target.value)} required />
              <input className="input-field" placeholder="Locality" value={catLocality} onChange={(e) => setCatLocality(e.target.value)} />
              <input type="number" className="input-field" placeholder="Price" value={catPrice} onChange={(e) => setCatPrice(e.target.value)} />
            </div>
            <div className="flex flex-col gap-2 sm:flex-row">
              <input className="input-field" placeholder="Category (e.g. 3 BHK Apartment)" value={catCategory} onChange={(e) => setCatCategory(e.target.value)} />
              <input className="input-field" placeholder="Short description" value={catDesc} onChange={(e) => setCatDesc(e.target.value)} />
              <button type="submit" className="btn-primary shrink-0 px-3 text-xs">Add</button>
            </div>
          </form>
          {catalog.map((c) => (
            <div key={c.id} className="flex items-center justify-between rounded border border-[#DCE3E8] bg-white px-3 py-2 text-xs">
              <span><strong>{c.title}</strong> <span className="text-[#566573]">· {c.locality} · {c.category} · ₹{c.price}</span></span>
              <button type="button" onClick={() => del("catalog", c.id)} className="text-[#566573] hover:text-[#A82A2A]"><Trash2 className="h-3.5 w-3.5" /></button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
