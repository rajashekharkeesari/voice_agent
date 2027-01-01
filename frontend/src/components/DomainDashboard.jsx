"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { CalendarOff, Pencil, PhoneCall, Plus, Settings2, Trash2, X } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

const DOMAIN_LABELS = {
  hospital: { resource: "Doctors", resOne: "Doctor", service: "Services", booking: "Appointments", catalog: "Catalog", catOne: "Item", subtitle: "Doctors, appointments, slots & knowledge" },
  clinic: { resource: "Doctors", resOne: "Doctor", service: "Services", booking: "Appointments", catalog: "Catalog", catOne: "Item", subtitle: "Doctors, appointments, slots & knowledge" },
  salon: { resource: "Stylists", resOne: "Stylist", service: "Treatments", booking: "Bookings", catalog: "Products", catOne: "Product", subtitle: "Hair, skin & grooming schedule" },
  real_estate: { resource: "Agents", resOne: "Agent", service: "Viewings", booking: "Site Visits", catalog: "Property Listings", catOne: "Listing", subtitle: "Listings, site visits & buyer callbacks" },
  dental: { resource: "Dentists", resOne: "Dentist", service: "Treatments", booking: "Appointments", catalog: "Catalog", catOne: "Item", subtitle: "Dental chairs, treatments & bookings" },
  diagnostic_lab: { resource: "Collection Bays", resOne: "Bay", service: "Packages", booking: "Test Bookings", catalog: "Lab Tests", catOne: "Lab Test", subtitle: "Test catalog, fasting slots & reports" },
  customer_support: { resource: "Specialists", resOne: "Specialist", service: "Topics", booking: "Tickets", catalog: "Help Articles", catOne: "Article", subtitle: "Policies, FAQs & callback requests" },
  service_desk: { resource: "Specialists", resOne: "Specialist", service: "Services", booking: "Requests", catalog: "Resources", catOne: "Item", subtitle: "Service intake, tickets & callbacks" },
  generic: { resource: "Specialists", resOne: "Specialist", service: "Services", booking: "Requests", catalog: "Catalog", catOne: "Item", subtitle: "Business overview & requests" },
};

export default function DomainDashboard({ agent }) {
  const { toast } = useToast();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [panel, setPanel] = useState(null); // null | "resource" | "service" | "catalog" | "slot" | "leave" | "kb"
  const [editingId, setEditingId] = useState(null);

  // Inline forms
  const [resName, setResName] = useState("");
  const [svcName, setSvcName] = useState("");
  const [svcDur, setSvcDur] = useState("30");
  const [svcPrice, setSvcPrice] = useState("");
  const [catTitle, setCatTitle] = useState("");
  const [catLocality, setCatLocality] = useState("");
  const [catCategory, setCatCategory] = useState("");
  const [catPrice, setCatPrice] = useState("");
  const [catDesc, setCatDesc] = useState("");
  const [slotResId, setSlotResId] = useState("");
  const [slotDate, setSlotDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [slotStart, setSlotStart] = useState("10:00");
  const [slotEnd, setSlotEnd] = useState("10:30");
  const [leaveResId, setLeaveResId] = useState("");
  const [leaveStart, setLeaveStart] = useState(() => new Date().toISOString().slice(0, 10));
  const [leaveEnd, setLeaveEnd] = useState(() => new Date().toISOString().slice(0, 10));
  const [kbTitle, setKbTitle] = useState("");
  const [kbCategory, setKbCategory] = useState("faq");
  const [kbContent, setKbContent] = useState("");

  const pack = (agent?.domain_pack || agent?.business_type || "generic").toLowerCase();
  const labels = DOMAIN_LABELS[pack] || DOMAIN_LABELS.generic;
  const isSupport = pack === "customer_support";
  const hasCatalog = pack === "real_estate" || pack === "diagnostic_lab" || pack === "customer_support" || (data?.catalog?.length > 0);

  const load = useCallback(async () => {
    if (!agent?.id) return;
    try {
      const d = await apiFetch(`/api/agents/${agent.id}/dashboard`);
      setData(d);
      if (d?.resources?.length) {
        setSlotResId((prev) => prev || String(d.resources[0].id));
        setLeaveResId((prev) => prev || String(d.resources[0].id));
      }
    } catch {
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [agent?.id]);

  useEffect(() => {
    setLoading(true);
    setPanel(null);
    load();
  }, [load]);

  const closePanel = () => {
    setPanel(null);
    setEditingId(null);
    setResName("");
    setSvcName(""); setSvcDur("30"); setSvcPrice("");
    setCatTitle(""); setCatLocality(""); setCatCategory(""); setCatPrice(""); setCatDesc("");
  };

  const startEditResource = (r) => {
    setEditingId(r.id);
    setResName(r.name || "");
    setPanel("resource");
  };

  const startEditService = (s) => {
    setEditingId(s.id);
    setSvcName(s.name || "");
    setSvcDur(String(s.duration_minutes ?? 30));
    setSvcPrice(String(s.price ?? ""));
    setPanel("service");
  };

  const startEditCatalog = (item) => {
    setEditingId(item.id);
    setCatTitle(item.title || "");
    setCatLocality(item.locality || "");
    setCatCategory(item.category || "");
    setCatPrice(String(item.price ?? ""));
    setCatDesc(item.description || "");
    setPanel("catalog");
  };

  const addResource = async (e) => {
    e.preventDefault();
    try {
      const url = editingId ? `/api/agents/${agent.id}/resources/${editingId}` : `/api/agents/${agent.id}/resources`;
      await apiFetch(url, {
        method: editingId ? "PUT" : "POST",
        body: JSON.stringify({ name: resName, resource_type: pack === "real_estate" ? "listing" : "staff" }),
      });
      closePanel();
      toast(`${labels.resOne} ${editingId ? "updated" : "added"}.`, "success");
      await load();
    } catch (err) {
      toast(`Failed: ${err.message}`, "error");
    }
  };

  const addService = async (e) => {
    e.preventDefault();
    try {
      const url = editingId ? `/api/agents/${agent.id}/services/${editingId}` : `/api/agents/${agent.id}/services`;
      await apiFetch(url, {
        method: editingId ? "PUT" : "POST",
        body: JSON.stringify({
          name: svcName,
          duration_minutes: Number(svcDur) || 30,
          price: Number(svcPrice) || 0,
        }),
      });
      closePanel();
      toast(`Service ${editingId ? "updated" : "added"}.`, "success");
      await load();
    } catch (err) {
      toast(`Failed: ${err.message}`, "error");
    }
  };

  const addCatalog = async (e) => {
    e.preventDefault();
    try {
      const url = editingId ? `/api/agents/${agent.id}/catalog/${editingId}` : `/api/agents/${agent.id}/catalog`;
      await apiFetch(url, {
        method: editingId ? "PUT" : "POST",
        body: JSON.stringify({
          title: catTitle,
          locality: catLocality,
          category: catCategory,
          price: Number(catPrice) || 0,
          description: catDesc,
        }),
      });
      closePanel();
      toast(`${labels.catOne} ${editingId ? "updated" : "added"}.`, "success");
      await load();
    } catch (err) {
      toast(`Failed: ${err.message}`, "error");
    }
  };

  const addSlot = async (e) => {
    e.preventDefault();
    try {
      await apiFetch(`/api/agents/${agent.id}/slots`, {
        method: "POST",
        body: JSON.stringify({ resource_id: Number(slotResId), date: slotDate, start_time: slotStart, end_time: slotEnd }),
      });
      setPanel(null);
      toast("Slot added.", "success");
      await load();
    } catch (err) {
      toast(`Failed: ${err.message}`, "error");
    }
  };

  const markLeave = async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch(`/api/agents/${agent.id}/resources/${leaveResId}/leave`, {
        method: "POST",
        body: JSON.stringify({ start_date: leaveStart, end_date: leaveEnd }),
      });
      setPanel(null);
      toast(`Leave saved (${res.blocked_slots} slots blocked).`, "success");
      await load();
    } catch (err) {
      toast(`Failed: ${err.message}`, "error");
    }
  };

  const addKb = async (e) => {
    e.preventDefault();
    try {
      await apiFetch(`/api/agents/${agent.id}/knowledge`, {
        method: "POST",
        body: JSON.stringify({ title: kbTitle, category: kbCategory, content: kbContent }),
      });
      setKbTitle(""); setKbContent("");
      setPanel(null);
      toast("Knowledge entry saved.", "success");
    } catch (err) {
      toast(`Failed: ${err.message}`, "error");
    }
  };

  const delItem = async (kind, id) => {
    try {
      await apiFetch(`/api/agents/${agent.id}/${kind}/${id}`, { method: "DELETE" });
      await load();
    } catch (err) {
      toast(`Delete failed: ${err.message}`, "error");
    }
  };

  if (loading) {
    return <p className="py-16 text-center text-sm text-[#566573]">Loading {agent?.business_name} dashboard…</p>;
  }

  const stats = data?.stats || {};

  return (
    <div className="space-y-5 p-4 sm:p-6">
      <div className="flex flex-col gap-3 border-b border-[#DCE3E8] pb-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold text-[#18222B]">{agent.business_name}</h1>
            <span className="rounded border border-[#B8DADA] bg-[#EEF6F6] px-2 py-0.5 text-[11px] font-medium capitalize text-[#0F6E6E]">
              {pack.replace("_", " ")} · {agent.agent_name}
            </span>
          </div>
          <p className="mt-1 text-xs text-[#566573]">{labels.subtitle}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href="/agents" className="btn-secondary inline-flex items-center gap-1.5 text-xs">
            <Settings2 className="h-3.5 w-3.5" /> Full Settings
          </Link>
          <Link href="/call" className="btn-primary inline-flex items-center gap-1.5 text-xs">
            <PhoneCall className="h-3.5 w-3.5" /> Test Call {agent.agent_name}
          </Link>
        </div>
      </div>

      {/* Quick actions bar — available for every domain */}
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={() => setPanel(panel === "resource" ? null : "resource")} className="btn-secondary inline-flex items-center gap-1 text-xs">
          <Plus className="h-3.5 w-3.5" /> Add {labels.resOne}
        </button>
        {!isSupport && (
          <button type="button" onClick={() => setPanel(panel === "service" ? null : "service")} className="btn-secondary inline-flex items-center gap-1 text-xs">
            <Plus className="h-3.5 w-3.5" /> Add Service
          </button>
        )}
        {hasCatalog && (
          <button type="button" onClick={() => setPanel(panel === "catalog" ? null : "catalog")} className="btn-secondary inline-flex items-center gap-1 text-xs">
            <Plus className="h-3.5 w-3.5" /> Add {labels.catOne}
          </button>
        )}
        {!isSupport && (
          <>
            <button type="button" onClick={() => setPanel(panel === "slot" ? null : "slot")} className="btn-secondary inline-flex items-center gap-1 text-xs">
              <Plus className="h-3.5 w-3.5" /> Add Slot
            </button>
            <button type="button" onClick={() => setPanel(panel === "leave" ? null : "leave")} className="btn-secondary inline-flex items-center gap-1 text-xs">
              <CalendarOff className="h-3.5 w-3.5" /> Mark Leave
            </button>
          </>
        )}
        <button type="button" onClick={() => setPanel(panel === "kb" ? null : "kb")} className="btn-secondary inline-flex items-center gap-1 text-xs">
          <Plus className="h-3.5 w-3.5" /> Add KB
        </button>
      </div>

      {/* Inline forms */}
      {panel && (
        <div className="rounded-lg border border-[#B8DADA] bg-[#F7FAFA] p-4">
          <div className="mb-3 flex items-center justify-between">
            <span className="text-xs font-semibold text-[#18222B]">
              {panel === "resource" && `${editingId ? "Edit" : "Add new"} ${labels.resOne}`}
              {panel === "service" && `${editingId ? "Edit" : "Add new"} service`}
              {panel === "catalog" && `${editingId ? "Edit" : "Add new"} ${labels.catOne}`}
              {panel === "slot" && "Add available slot"}
              {panel === "leave" && `Mark ${labels.resOne} leave`}
              {panel === "kb" && "Add knowledge base entry"}
            </span>
            <button type="button" onClick={closePanel} className="text-[#566573] hover:text-[#18222B]">
              <X className="h-4 w-4" />
            </button>
          </div>

          {panel === "resource" && (
            <form onSubmit={addResource} className="flex flex-col gap-2 sm:flex-row">
              <input className="input-field flex-1" placeholder={`${labels.resOne} name`} value={resName} onChange={(e) => setResName(e.target.value)} required />
              <button type="submit" className="btn-primary text-xs">Save</button>
            </form>
          )}
          {panel === "service" && (
            <form onSubmit={addService} className="grid grid-cols-1 gap-2 sm:grid-cols-4">
              <input className="input-field sm:col-span-2" placeholder="Service name (e.g. Consultation)" value={svcName} onChange={(e) => setSvcName(e.target.value)} required />
              <input type="number" className="input-field" placeholder="Minutes (30)" value={svcDur} onChange={(e) => setSvcDur(e.target.value)} />
              <input type="number" className="input-field" placeholder="Price (₹)" value={svcPrice} onChange={(e) => setSvcPrice(e.target.value)} />
              <button type="submit" className="btn-primary text-xs sm:col-span-4 sm:w-32">Save service</button>
            </form>
          )}
          {panel === "catalog" && (
            <form onSubmit={addCatalog} className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <input className="input-field sm:col-span-2" placeholder={`${labels.catOne} title`} value={catTitle} onChange={(e) => setCatTitle(e.target.value)} required />
              <input type="number" className="input-field" placeholder="Price (₹)" value={catPrice} onChange={(e) => setCatPrice(e.target.value)} />
              <input className="input-field" placeholder="Locality / group" value={catLocality} onChange={(e) => setCatLocality(e.target.value)} />
              <input className="input-field" placeholder="Category" value={catCategory} onChange={(e) => setCatCategory(e.target.value)} />
              <input className="input-field" placeholder="Short description" value={catDesc} onChange={(e) => setCatDesc(e.target.value)} />
              <button type="submit" className="btn-primary text-xs sm:col-span-3 sm:w-32">Save {labels.catOne}</button>
            </form>
          )}
          {panel === "slot" && (
            <form onSubmit={addSlot} className="grid grid-cols-1 gap-2 sm:grid-cols-5">
              <select className="input-field" value={slotResId} onChange={(e) => setSlotResId(e.target.value)} required>
                {(data?.resources || []).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
              <input type="date" className="input-field" value={slotDate} onChange={(e) => setSlotDate(e.target.value)} required />
              <input type="time" className="input-field" value={slotStart} onChange={(e) => setSlotStart(e.target.value)} required />
              <input type="time" className="input-field" value={slotEnd} onChange={(e) => setSlotEnd(e.target.value)} required />
              <button type="submit" className="btn-primary text-xs">Add slot</button>
            </form>
          )}
          {panel === "leave" && (
            <form onSubmit={markLeave} className="grid grid-cols-1 gap-2 sm:grid-cols-4">
              <select className="input-field" value={leaveResId} onChange={(e) => setLeaveResId(e.target.value)} required>
                {(data?.resources || []).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
              <input type="date" className="input-field" value={leaveStart} onChange={(e) => setLeaveStart(e.target.value)} required />
              <input type="date" className="input-field" value={leaveEnd} onChange={(e) => setLeaveEnd(e.target.value)} required />
              <button type="submit" className="btn-primary text-xs">Block slots</button>
            </form>
          )}
          {panel === "kb" && (
            <form onSubmit={addKb} className="space-y-2">
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <input className="input-field sm:col-span-2" placeholder="Title (e.g. Parking, Cancellation)" value={kbTitle} onChange={(e) => setKbTitle(e.target.value)} required />
                <select className="input-field" value={kbCategory} onChange={(e) => setKbCategory(e.target.value)}>
                  <option value="faq">FAQ</option>
                  <option value="policy">Policy</option>
                  <option value="pricing">Pricing</option>
                  <option value="directions">Directions</option>
                </select>
              </div>
              <textarea rows={2} className="input-field" placeholder="Answer or policy text…" value={kbContent} onChange={(e) => setKbContent(e.target.value)} required />
              <button type="submit" className="btn-primary text-xs">Save entry</button>
            </form>
          )}
        </div>
      )}

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-lg border border-[#DCE3E8] bg-white p-4">
          <div className="text-xs text-[#566573]">{hasCatalog ? labels.catalog : labels.resource}</div>
          <div className="mt-1 text-2xl font-semibold text-[#18222B]">{hasCatalog ? stats.catalog || 0 : stats.resources || 0}</div>
        </div>
        {!isSupport && (
          <div className="rounded-lg border border-[#DCE3E8] bg-white p-4">
            <div className="text-xs text-[#566573]">Open Slots</div>
            <div className="mt-1 text-2xl font-semibold text-[#0F6E6E]">{stats.available_slots || 0}</div>
          </div>
        )}
        <div className="rounded-lg border border-[#DCE3E8] bg-white p-4">
          <div className="text-xs text-[#566573]">{labels.service}</div>
          <div className="mt-1 text-2xl font-semibold text-[#18222B]">{stats.services || 0}</div>
        </div>
        <div className="rounded-lg border border-[#DCE3E8] bg-white p-4">
          <div className="text-xs text-[#566573]">{isSupport ? "Callbacks / Tickets" : labels.booking}</div>
          <div className="mt-1 text-2xl font-semibold text-[#18222B]">{isSupport ? stats.callbacks || 0 : stats.bookings || 0}</div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Catalog OR Resources */}
        <section className="rounded-lg border border-[#DCE3E8] bg-white p-4">
          <h2 className="mb-3 text-sm font-semibold text-[#18222B]">{hasCatalog ? labels.catalog : labels.resource}</h2>
          {hasCatalog ? (
            data?.catalog?.length ? (
              <div className="space-y-2">
                {data.catalog.map((item) => (
                  <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-[#E6ECEF] bg-[#F8FAFB] px-3 py-2 text-xs">
                    <div className="min-w-0">
                      <div className="font-medium text-[#18222B]">{item.title}</div>
                      <div className="text-[#566573]">{[item.locality, item.category].filter(Boolean).join(" · ")}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      {item.price > 0 && <span className="font-semibold text-[#0F6E6E]">₹{Number(item.price).toLocaleString("en-IN")}</span>}
                      <button type="button" onClick={() => startEditCatalog(item)} title={`Edit ${labels.catOne}`} className="text-[#566573] hover:text-[#0F6E6E]"><Pencil className="h-3.5 w-3.5" /></button>
                      <button type="button" onClick={() => delItem("catalog", item.id)} title={`Delete ${labels.catOne}`} className="text-[#566573] hover:text-[#A82A2A]"><Trash2 className="h-3.5 w-3.5" /></button>
                    </div>
                  </div>
                ))}
              </div>
            ) : <p className="text-xs text-[#566573]">No items added yet.</p>
          ) : data?.resources?.length ? (
            <div className="space-y-2">
              {data.resources.map((r) => (
                <div key={r.id} className="flex items-center justify-between gap-2 rounded border border-[#E6ECEF] bg-[#F8FAFB] px-3 py-2 text-xs">
                  <span className="font-medium text-[#18222B]">{r.name}</span>
                  <div className="flex items-center gap-2">
                    <span className="text-[#0F6E6E]">{r.available_slots} free slots</span>
                    <button type="button" onClick={() => startEditResource(r)} title={`Edit ${labels.resOne}`} className="text-[#566573] hover:text-[#0F6E6E]"><Pencil className="h-3.5 w-3.5" /></button>
                    <button type="button" onClick={() => delItem("resources", r.id)} title={`Delete ${labels.resOne}`} className="text-[#566573] hover:text-[#A82A2A]"><Trash2 className="h-3.5 w-3.5" /></button>
                  </div>
                </div>
              ))}
            </div>
          ) : <p className="text-xs text-[#566573]">No {labels.resource.toLowerCase()} added yet.</p>}
        </section>

        {/* Services OR Callbacks */}
        <section className="rounded-lg border border-[#DCE3E8] bg-white p-4">
          <h2 className="mb-3 text-sm font-semibold text-[#18222B]">{isSupport ? "Callbacks & Escalations" : labels.service}</h2>
          {isSupport ? (
            data?.callbacks?.length ? (
              <div className="space-y-2">
                {data.callbacks.map((cb) => (
                  <div key={cb.id} className="rounded border border-[#E6ECEF] bg-[#F8FAFB] px-3 py-2 text-xs">
                    <div className="font-medium text-[#18222B]">{cb.name} · {cb.phone_number}</div>
                    <div className="text-[#566573]">{cb.reason}</div>
                  </div>
                ))}
              </div>
            ) : <p className="text-xs text-[#566573]">No callbacks or escalations yet.</p>
          ) : data?.services?.length ? (
            <div className="space-y-2">
              {data.services.map((s) => (
                <div key={s.id} className="flex items-center justify-between gap-2 rounded border border-[#E6ECEF] bg-[#F8FAFB] px-3 py-2 text-xs">
                  <span className="font-medium text-[#18222B]">{s.name} <span className="text-[#566573]">· {s.duration_minutes}m</span></span>
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-[#0F6E6E]">₹{Number(s.price).toLocaleString("en-IN")}</span>
                    <button type="button" onClick={() => startEditService(s)} title="Edit service" className="text-[#566573] hover:text-[#0F6E6E]"><Pencil className="h-3.5 w-3.5" /></button>
                    <button type="button" onClick={() => delItem("services", s.id)} title="Delete service" className="text-[#566573] hover:text-[#A82A2A]"><Trash2 className="h-3.5 w-3.5" /></button>
                  </div>
                </div>
              ))}
            </div>
          ) : <p className="text-xs text-[#566573]">No {labels.service.toLowerCase()} added yet.</p>}
        </section>
      </div>
    </div>
  );
}
