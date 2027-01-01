"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  Search,
  Plus,
  Pencil,
  Trash2,
  X,
  Check,
  PhoneCall,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useDebounce } from "@/lib/useDebounce";
import { useToast } from "@/components/ToastProvider";
import { useAppShell } from "@/components/AppShell";
import Pagination from "@/components/Pagination";
import DomainDashboard from "@/components/DomainDashboard";

const BOOKINGS_PAGE_SIZE = 15;

export default function DashboardHomePage() {
  const router = useRouter();
  const { toast } = useToast();
  const { agents: shellAgents, activeAgent: shellActiveAgent } = useAppShell();

  const [checking, setChecking] = useState(true);
  const [activeAgent, setActiveAgent] = useState(shellActiveAgent || null);
  const [overview, setOverview] = useState(null);
  const [bookings, setBookings] = useState([]);
  const [callbacks, setCallbacks] = useState([]);
  const [directory, setDirectory] = useState({ departments: [], doctors: [] });

  const [docSearch, setDocSearch] = useState("");
  const [selectedDocId, setSelectedDocId] = useState("all"); // "all" or numeric doctor id
  const [selectedBookingId, setSelectedBookingId] = useState(null);
  const [bookingPage, setBookingPage] = useState(1);

  // Inline forms
  const [activePanel, setActivePanel] = useState(null); // null | "edit" | "leave" | "slots" | "addDoc" | "addDept"
  const [editName, setEditName] = useState("");
  const [editDeptId, setEditDeptId] = useState("");
  const [leaveStart, setLeaveStart] = useState(() => new Date().toISOString().slice(0, 10));
  const [leaveEnd, setLeaveEnd] = useState(() => new Date().toISOString().slice(0, 10));
  const [leaveReason, setLeaveReason] = useState("On leave");
  const [slotDate, setSlotDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [slotStart, setSlotStart] = useState("09:00");
  const [slotEnd, setSlotEnd] = useState("12:00");
  const [slotMins, setSlotMins] = useState(30);
  const [newDeptName, setNewDeptName] = useState("");
  const [newDocName, setNewDocName] = useState("");
  const [newDocDeptId, setNewDocDeptId] = useState("");

  useEffect(() => {
    if (shellActiveAgent) setActiveAgent(shellActiveAgent);
    if (Array.isArray(shellAgents) && shellAgents.length === 0) {
      // wait until loadData confirms before redirecting
    }
  }, [shellActiveAgent, shellAgents]);

  const loadData = useCallback(async () => {
    try {
      const [ov, bk, cb, dir] = await Promise.all([
        apiFetch("/api/dashboard/overview"),
        apiFetch("/api/bookings"),
        apiFetch("/api/callbacks"),
        apiFetch("/api/doctors"),
      ]);

      if (shellAgents && shellAgents.length === 0) {
        const fetchedAgents = await apiFetch("/api/agents").catch(() => null);
        if (Array.isArray(fetchedAgents) && fetchedAgents.length === 0) {
          router.replace("/onboarding");
          return;
        }
        if (Array.isArray(fetchedAgents) && fetchedAgents.length > 0) {
          setActiveAgent(fetchedAgents.find((a) => a.is_active) || fetchedAgents[0]);
        }
      } else if (shellActiveAgent) {
        setActiveAgent(shellActiveAgent);
      }

      setOverview(ov);
      setBookings(bk);
      setCallbacks(cb);
      setDirectory(dir);

      if (dir.doctors.length) {
        setSelectedDocId((prev) =>
          prev === "all" || (prev && dir.doctors.some((d) => d.id === prev)) ? prev : "all",
        );
      }
      if (dir.departments.length && !newDocDeptId) {
        setNewDocDeptId(String(dir.departments[0].id));
      }
      if (bk.length) {
        setSelectedBookingId((prev) =>
          prev && bk.some((b) => b.id === prev) ? prev : bk[0].id,
        );
      }
    } catch (err) {
      toast(`Could not load schedule: ${err.message}`, "error");
    } finally {
      setChecking(false);
    }
  }, [newDocDeptId, router, toast]);

  useEffect(() => {
    loadData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const debouncedDocSearch = useDebounce(docSearch, 180);

  const filteredDoctors = useMemo(() => {
    const q = debouncedDocSearch.trim().toLowerCase();
    if (!q) return directory.doctors;
    return directory.doctors.filter(
      (d) =>
        d.name.toLowerCase().includes(q) ||
        d.department_name.toLowerCase().includes(q),
    );
  }, [directory.doctors, debouncedDocSearch]);

  const showingAll = selectedDocId === "all" || !selectedDocId;

  const selectedDoc = useMemo(
    () => (showingAll ? null : directory.doctors.find((d) => d.id === selectedDocId) || null),
    [directory.doctors, selectedDocId, showingAll],
  );

  const doctorBookings = useMemo(() => {
    if (showingAll || !selectedDoc) return bookings;
    return bookings.filter(
      (b) => b.doctor_id === selectedDoc.id || b.doctor_name === selectedDoc.name,
    );
  }, [bookings, selectedDoc, showingAll]);

  const paginatedBookings = useMemo(() => {
    const start = (bookingPage - 1) * BOOKINGS_PAGE_SIZE;
    return doctorBookings.slice(start, start + BOOKINGS_PAGE_SIZE);
  }, [doctorBookings, bookingPage]);

  useEffect(() => {
    setBookingPage(1);
  }, [selectedDocId]);

  const selectedBooking = useMemo(
    () =>
      doctorBookings.find((b) => b.id === selectedBookingId) ||
      paginatedBookings[0] ||
      doctorBookings[0] ||
      null,
    [doctorBookings, paginatedBookings, selectedBookingId],
  );

  const pendingCallbacks = useMemo(
    () => callbacks.filter((c) => c.status === "pending"),
    [callbacks],
  );

  const handleSaveEdit = async (e) => {
    e.preventDefault();
    if (!selectedDoc) return;
    try {
      await apiFetch(`/api/doctors/${selectedDoc.id}`, {
        method: "PATCH",
        body: JSON.stringify({ name: editName.trim(), department_id: Number(editDeptId) }),
      });
      setActivePanel(null);
      toast("Doctor details saved.", "success");
      loadData();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  const handleDeleteDoc = async () => {
    if (!selectedDoc) return;
    if (!window.confirm(`Delete ${selectedDoc.name}? Unbooked slots and leave history will be removed.`)) {
      return;
    }
    try {
      await apiFetch(`/api/doctors/${selectedDoc.id}`, { method: "DELETE" });
      setActivePanel(null);
      toast(`${selectedDoc.name} deleted.`, "success");
      loadData();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  const handleAddLeave = async (e) => {
    e.preventDefault();
    if (!selectedDoc) return;
    try {
      await apiFetch(`/api/doctors/${selectedDoc.id}/leaves`, {
        method: "POST",
        body: JSON.stringify({
          start_date: leaveStart,
          end_date: leaveEnd,
          reason: leaveReason || "On leave",
        }),
      });
      setActivePanel(null);
      toast(`${selectedDoc.name} marked on leave.`, "success");
      loadData();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  const handleRemoveLeave = async (leaveId) => {
    try {
      await apiFetch(`/api/leaves/${leaveId}`, { method: "DELETE" });
      toast("Leave removed.", "success");
      loadData();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  const handleGenerateSlots = async (e) => {
    e.preventDefault();
    if (!selectedDoc) return;
    try {
      const res = await apiFetch(`/api/doctors/${selectedDoc.id}/slots`, {
        method: "POST",
        body: JSON.stringify({
          date: slotDate,
          start_time: slotStart,
          end_time: slotEnd,
          slot_minutes: Number(slotMins),
        }),
      });
      setActivePanel(null);
      toast(`Added ${res.created} slots for ${selectedDoc.name}.`, "success");
      loadData();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  const handleAddDepartment = async (e) => {
    e.preventDefault();
    if (!newDeptName.trim()) return;
    try {
      await apiFetch("/api/departments", {
        method: "POST",
        body: JSON.stringify({ name: newDeptName.trim() }),
      });
      setNewDeptName("");
      setActivePanel(null);
      toast("Department added.", "success");
      loadData();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  const handleAddDoctor = async (e) => {
    e.preventDefault();
    if (!newDocName.trim() || !newDocDeptId) return;
    try {
      const created = await apiFetch("/api/doctors", {
        method: "POST",
        body: JSON.stringify({ name: newDocName.trim(), department_id: Number(newDocDeptId) }),
      });
      setNewDocName("");
      setActivePanel(null);
      if (created?.id) setSelectedDocId(created.id);
      toast("Doctor added.", "success");
      loadData();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  const handleCancelBooking = async (id) => {
    const prevBookings = bookings;
    const prevOverview = overview;
    setBookings((list) =>
      list.map((b) => (b.id === id ? { ...b, status: "Cancelled" } : b)),
    );
    setOverview((ov) =>
      ov
        ? { ...ov, scheduled_bookings: Math.max(0, (ov.scheduled_bookings || 0) - 1) }
        : ov,
    );
    try {
      await apiFetch(`/api/bookings/${id}/cancel`, { method: "PATCH" });
      toast(`Appointment #${id} cancelled.`, "success");
    } catch (err) {
      setBookings(prevBookings);
      setOverview(prevOverview);
      toast(err.message, "error");
    }
  };

  const handleCompleteCallback = async (id) => {
    const prevCallbacks = callbacks;
    setCallbacks((list) =>
      list.map((c) => (c.id === id ? { ...c, status: "completed" } : c)),
    );
    try {
      await apiFetch(`/api/callbacks/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "completed" }),
      });
      toast("Callback marked done.", "success");
    } catch (err) {
      setCallbacks(prevCallbacks);
      toast(err.message, "error");
    }
  };

  if (checking) {
    return (
      <div className="mx-auto max-w-[1440px] animate-pulse space-y-4 p-4 sm:p-6">
        <div className="h-8 w-56 rounded bg-[#E6ECEF]" />
        <div className="sheet grid grid-cols-2 sm:grid-cols-5">
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="space-y-2 border-[#DCE3E8] px-4 py-3 sm:border-l first:border-l-0">
              <div className="h-3 w-20 rounded bg-[#E6ECEF]" />
              <div className="h-6 w-12 rounded bg-[#DCE3E8]" />
            </div>
          ))}
        </div>
        <div className="sheet grid min-h-[420px] grid-cols-1 divide-y divide-[#DCE3E8] lg:grid-cols-12 lg:divide-x lg:divide-y-0">
          <div className="space-y-3 p-4 lg:col-span-3">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="h-10 rounded bg-[#E6ECEF]" />
            ))}
          </div>
          <div className="space-y-3 p-5 lg:col-span-9">
            {[0, 1, 2, 3, 4, 5].map((i) => (
              <div key={i} className="h-9 rounded bg-[#EDF1F4]" />
            ))}
          </div>
        </div>
      </div>
    );
  }

  const activePack = String(activeAgent?.domain_pack || activeAgent?.business_type || "hospital").toLowerCase();
  if (activeAgent && !["hospital", "clinic", ""].includes(activePack)) {
    return <DomainDashboard agent={activeAgent} />;
  }

  return (
    <div className="mx-auto flex max-w-[1440px] flex-col p-4 sm:p-6 lg:h-full lg:overflow-hidden">
      {/* Header row */}
      <div className="mb-4 flex shrink-0 flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#18222B]">
            Front-desk schedule
          </h1>
          <p className="mt-1 max-w-[65ch] text-sm text-[#566573]">
            {activeAgent
              ? `${activeAgent.agent_name} is answering calls for ${activeAgent.business_name}. Select a doctor to view appointments, add slots, or record leave.`
              : "Select a doctor to view appointments, add slots, or record leave."}
          </p>
        </div>
        <Link href="/call" className="btn-primary w-full sm:w-auto">
          <PhoneCall className="h-4 w-4" strokeWidth={1.75} />
          Start a test call
        </Link>
      </div>

      {/* Flat ledger summary strip */}
      <div className="sheet mb-4 grid shrink-0 grid-cols-2 sm:grid-cols-5">
        {[
          ["Bookings today", overview?.today_bookings ?? 0],
          ["Scheduled", overview?.scheduled_bookings ?? 0],
          ["Pending callbacks", pendingCallbacks.length],
          ["Total calls", overview?.total_calls ?? 0],
          ["Total cost", `₹${(overview?.total_rupees || 0).toFixed(2)}`],
        ].map(([label, value], idx) => (
          <div
            key={label}
            className={`border-[#DCE3E8] px-4 py-3 ${
              idx === 4 ? "col-span-2 border-t sm:col-span-1 sm:border-l sm:border-t-0" : ""
            } ${idx % 2 === 1 ? "border-l sm:border-l" : ""} ${
              idx >= 2 && idx < 4 ? "border-t sm:border-t-0" : ""
            } ${idx > 0 && idx < 4 ? "sm:border-l" : ""}`}
          >
            <div className="text-xs text-[#566573]">{label}</div>
            <div className="mt-0.5 font-mono text-xl font-medium text-[#18222B] tabular-nums">
              {value}
            </div>
          </div>
        ))}
      </div>

      {/* 3-Zone Architectural Ledger (independent column scrolling on desktop) */}
      <div className="sheet grid grid-cols-1 divide-y divide-[#DCE3E8] lg:min-h-0 lg:flex-1 lg:grid-cols-12 lg:divide-x lg:divide-y-0 lg:overflow-hidden">
        {/* Zone 1: Doctor directory */}
        <section className="flex flex-col lg:col-span-3 lg:min-h-0 lg:overflow-hidden">
          <div className="flex items-center justify-between border-b border-[#DCE3E8] px-4 py-3">
            <h2 className="text-sm font-semibold text-[#18222B]">
              Doctors ({directory.doctors.length})
            </h2>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => setActivePanel(activePanel === "addDept" ? null : "addDept")}
                className="rounded px-2 py-1 text-xs text-[#566573] hover:bg-[#F6F8F9] hover:text-[#18222B]"
              >
                + Dept
              </button>
              <button
                type="button"
                onClick={() => setActivePanel(activePanel === "addDoc" ? null : "addDoc")}
                className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium text-[#0F6E6E] hover:bg-[#EBF4F4]"
              >
                <Plus className="h-3.5 w-3.5" /> Doctor
              </button>
            </div>
          </div>

          <div className="border-b border-[#DCE3E8] p-3">
            <div className="relative flex items-center">
              <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-[#8A98A5]" />
              <input
                className="w-full rounded border border-[#DCE3E8] bg-[#F6F8F9] py-1.5 pl-8 pr-3 text-xs text-[#18222B] placeholder-[#8A98A5] outline-none focus:border-[#0F6E6E] focus:bg-white"
                placeholder="Filter by name or department"
                value={docSearch}
                onChange={(e) => setDocSearch(e.target.value)}
              />
            </div>
          </div>

          <div className="max-h-[420px] flex-1 divide-y divide-[#EDF1F4] overflow-y-auto lg:max-h-none">
            {/* All appointments option */}
            <button
              type="button"
              onClick={() => {
                setSelectedDocId("all");
                setActivePanel(null);
              }}
              className={`flex w-full items-start justify-between gap-2 border-l-[3px] px-4 py-3 text-left transition-colors ${
                showingAll
                  ? "border-[#0F6E6E] bg-[#EBF4F4]"
                  : "border-transparent hover:bg-[#F6F8F9]"
              }`}
            >
              <div className="min-w-0">
                <div className={`truncate text-sm ${showingAll ? "font-semibold text-[#0F6E6E]" : "font-medium text-[#18222B]"}`}>
                  All appointments
                </div>
                <div className="truncate text-xs text-[#566573]">
                  Every doctor
                </div>
              </div>
              <span className="shrink-0 font-mono text-xs text-[#566573] tabular-nums">
                {bookings.length}
              </span>
            </button>

            {filteredDoctors.map((doc) => {
              const isSelected = selectedDoc?.id === doc.id;
              return (
                <button
                  key={doc.id}
                  type="button"
                  onClick={() => {
                    setSelectedDocId(doc.id);
                    setActivePanel(null);
                  }}
                  className={`flex w-full items-start justify-between gap-2 border-l-[3px] px-4 py-3 text-left transition-colors ${
                    isSelected
                      ? "border-[#0F6E6E] bg-[#EBF4F4]"
                      : "border-transparent hover:bg-[#F6F8F9]"
                  }`}
                >
                  <div className="min-w-0">
                    <div className={`truncate text-sm ${isSelected ? "font-semibold text-[#0F6E6E]" : "font-medium text-[#18222B]"}`}>
                      {doc.name}
                    </div>
                    <div className="truncate text-xs text-[#566573]">
                      {doc.department_name}
                    </div>
                  </div>
                  <div className="shrink-0 text-right">
                    {doc.on_leave_today ? (
                      <span className="inline-block rounded border border-[#E5C99A] bg-[#FDF6E9] px-1.5 py-0.5 text-[11px] font-medium text-[#A66300]">
                        On leave
                      </span>
                    ) : (
                      <span className="font-mono text-xs text-[#566573] tabular-nums">
                        {doc.available_slots} slots
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
            {!filteredDoctors.length && (
              <p className="px-4 py-8 text-xs text-[#566573]">No matching doctors.</p>
            )}
          </div>
        </section>

        {/* Zone 2: Selected Doctor (or All Appointments) + Table + Callbacks */}
        <section className="flex flex-col lg:col-span-6 lg:min-h-0 lg:overflow-y-auto">
          {showingAll ? (
            <>
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#DCE3E8] px-5 py-4">
                <div>
                  <h2 className="text-lg font-semibold text-[#18222B]">
                    All appointments
                  </h2>
                  <div className="mt-0.5 text-xs text-[#566573]">
                    Showing{" "}
                    <span className="font-mono tabular-nums text-[#18222B]">{bookings.length}</span>{" "}
                    total bookings across all doctors. Pick a doctor on the left to manage leave or slots.
                  </div>
                </div>
              </div>

              {(activePanel === "addDoc" || activePanel === "addDept") && (
                <>
                  {activePanel === "addDoc" && (
                    <form
                      onSubmit={handleAddDoctor}
                      className="grid grid-cols-1 gap-2 border-b border-[#DCE3E8] bg-[#F6F8F9] px-5 py-3 sm:grid-cols-3"
                    >
                      <input className="input-field py-1.5 text-xs" placeholder="Doctor full name" value={newDocName} onChange={(e) => setNewDocName(e.target.value)} required />
                      <select className="input-field py-1.5 text-xs" value={newDocDeptId} onChange={(e) => setNewDocDeptId(e.target.value)}>
                        {directory.departments.map((d) => (
                          <option key={d.id} value={String(d.id)}>{d.name}</option>
                        ))}
                      </select>
                      <div className="flex justify-end gap-1.5">
                        <button type="button" onClick={() => setActivePanel(null)} className="btn-secondary py-1 text-xs">Cancel</button>
                        <button type="submit" className="btn-primary py-1 text-xs">Save doctor</button>
                      </div>
                    </form>
                  )}
                  {activePanel === "addDept" && (
                    <form
                      onSubmit={handleAddDepartment}
                      className="flex flex-wrap gap-2 border-b border-[#DCE3E8] bg-[#F6F8F9] px-5 py-3"
                    >
                      <input className="input-field flex-1 py-1.5 text-xs" placeholder="Department name (e.g. Orthopedics)" value={newDeptName} onChange={(e) => setNewDeptName(e.target.value)} required />
                      <button type="button" onClick={() => setActivePanel(null)} className="btn-secondary py-1 text-xs">Cancel</button>
                      <button type="submit" className="btn-primary py-1 text-xs">Save department</button>
                    </form>
                  )}
                </>
              )}

              <div className="flex-1 overflow-x-auto">
                {!bookings.length ? (
                  <p className="px-5 py-10 text-sm text-[#566573]">No bookings yet.</p>
                ) : (
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-[#DCE3E8] bg-[#F6F8F9] text-xs font-medium text-[#566573]">
                      <tr>
                        <th className="px-4 py-2.5">ID</th>
                        <th className="px-3 py-2.5">Patient</th>
                        <th className="px-3 py-2.5">Doctor</th>
                        <th className="px-3 py-2.5">Time</th>
                        <th className="px-4 py-2.5">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#EDF1F4]">
                      {paginatedBookings.map((b) => {
                        const isSel = selectedBooking?.id === b.id;
                        return (
                          <tr
                            key={b.id}
                            onClick={() => setSelectedBookingId(b.id)}
                            className={`cursor-pointer border-l-[3px] transition-colors ${
                              isSel
                                ? "border-[#0F6E6E] bg-[#EBF4F4]"
                                : "border-transparent hover:bg-[#F6F8F9]"
                            }`}
                          >
                            <td className="px-4 py-3 font-mono text-xs text-[#566573]">#{b.id}</td>
                            <td className="px-3 py-3 font-medium text-[#18222B]">{b.patient_name}</td>
                            <td className="px-3 py-3 text-xs text-[#566573]">
                              <div className="font-medium text-[#18222B]">{b.doctor_name}</div>
                              <div>{b.department_name}</div>
                            </td>
                            <td className="whitespace-nowrap px-3 py-3 font-mono text-xs text-[#566573] tabular-nums">
                              {b.appointment_date
                                ? new Date(b.appointment_date).toLocaleString("en-IN", {
                                    day: "2-digit",
                                    month: "short",
                                    hour: "2-digit",
                                    minute: "2-digit",
                                  })
                                : "—"}
                            </td>
                            <td className="px-4 py-3">
                              <span
                                className={`inline-block rounded border px-2 py-0.5 text-xs ${
                                  b.status === "Scheduled"
                                    ? "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
                                    : "border-[#DCE3E8] bg-[#F6F8F9] text-[#566573]"
                                }`}
                              >
                                {b.status}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                )}
              </div>
              <Pagination
                page={bookingPage}
                pageSize={BOOKINGS_PAGE_SIZE}
                total={doctorBookings.length}
                onPageChange={setBookingPage}
              />

              {pendingCallbacks.length > 0 && (
                <div className="border-t border-[#DCE3E8]">
                  <div className="border-b border-[#EDF1F4] bg-[#FDF6E9]/60 px-5 py-2 text-xs font-medium text-[#A66300]">
                    Pending callbacks ({pendingCallbacks.length})
                  </div>
                  <div className="divide-y divide-[#EDF1F4]">
                    {pendingCallbacks.slice(0, 5).map((c) => (
                      <div key={c.id} className="flex items-center justify-between gap-3 px-5 py-2.5 text-xs">
                        <div className="min-w-0">
                          <span className="font-medium text-[#18222B]">{c.name || "Caller"}</span>
                          <span className="ml-2 font-mono text-[#566573]">{c.phone_number}</span>
                          {c.reason && <span className="ml-2 text-[#566573]">· {c.reason}</span>}
                        </div>
                        <button
                          type="button"
                          onClick={() => handleCompleteCallback(c.id)}
                          className="btn-secondary shrink-0 px-2.5 py-1 text-xs"
                        >
                          Mark done
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : selectedDoc ? (
            <>
              {/* Doctor Header */}
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#DCE3E8] px-5 py-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-lg font-semibold text-[#18222B]">
                      {selectedDoc.name}
                    </h2>
                    {selectedDoc.on_leave_today && (
                      <span className="rounded border border-[#E5C99A] bg-[#FDF6E9] px-2 py-0.5 text-xs font-medium text-[#A66300]">
                        On leave today
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 text-xs text-[#566573]">
                    {selectedDoc.department_name} ·{" "}
                    <span className="font-mono tabular-nums text-[#18222B]">
                      {selectedDoc.available_slots}
                    </span>{" "}
                    free slots ·{" "}
                    <span className="font-mono tabular-nums text-[#18222B]">
                      {selectedDoc.scheduled_appointments ?? 0}
                    </span>{" "}
                    scheduled
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setActivePanel(activePanel === "leave" ? null : "leave")}
                    className="btn-secondary px-2.5 py-1.5 text-xs"
                  >
                    Mark leave
                  </button>
                  <button
                    type="button"
                    onClick={() => setActivePanel(activePanel === "slots" ? null : "slots")}
                    className="btn-secondary px-2.5 py-1.5 text-xs"
                  >
                    Add slots
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setEditName(selectedDoc.name);
                      setEditDeptId(String(selectedDoc.department_id));
                      setActivePanel(activePanel === "edit" ? null : "edit");
                    }}
                    className="btn-secondary px-2 py-1.5 text-xs"
                    title="Edit doctor"
                    aria-label="Edit doctor"
                  >
                    <Pencil className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={handleDeleteDoc}
                    className="btn-danger px-2 py-1.5"
                    title="Delete doctor"
                    aria-label="Delete doctor"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              {/* Active leaves strip */}
              {selectedDoc.leaves?.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 border-b border-[#DCE3E8] bg-[#FDF6E9] px-5 py-2 text-xs text-[#A66300]">
                  <span className="font-medium">Scheduled leave:</span>
                  {selectedDoc.leaves.map((lv) => (
                    <span
                      key={lv.id}
                      className="inline-flex items-center gap-1 rounded border border-[#E5C99A] bg-white px-2 py-0.5 font-mono text-[11px]"
                    >
                      {lv.start_date === lv.end_date
                        ? lv.start_date
                        : `${lv.start_date} to ${lv.end_date}`}{" "}
                      ({lv.reason})
                      <button
                        type="button"
                        onClick={() => handleRemoveLeave(lv.id)}
                        className="ml-0.5 hover:text-[#A82A2A]"
                        aria-label="Remove leave"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))}
                </div>
              )}

              {/* Inline forms */}
              {activePanel === "edit" && (
                <form
                  onSubmit={handleSaveEdit}
                  className="grid grid-cols-1 gap-2 border-b border-[#DCE3E8] bg-[#F6F8F9] px-5 py-3 sm:grid-cols-3"
                >
                  <input className="input-field py-1.5 text-xs" value={editName} onChange={(e) => setEditName(e.target.value)} required />
                  <select className="input-field py-1.5 text-xs" value={editDeptId} onChange={(e) => setEditDeptId(e.target.value)}>
                    {directory.departments.map((d) => (
                      <option key={d.id} value={String(d.id)}>{d.name}</option>
                    ))}
                  </select>
                  <div className="flex justify-end gap-2">
                    <button type="button" onClick={() => setActivePanel(null)} className="btn-secondary py-1 text-xs">Cancel</button>
                    <button type="submit" className="btn-primary py-1 text-xs"><Check className="h-3.5 w-3.5" /> Save</button>
                  </div>
                </form>
              )}

              {activePanel === "leave" && (
                <form
                  onSubmit={handleAddLeave}
                  className="grid grid-cols-1 gap-2 border-b border-[#DCE3E8] bg-[#FDF6E9]/50 px-5 py-3 sm:grid-cols-4"
                >
                  <input type="date" className="input-field py-1.5 text-xs" value={leaveStart} onChange={(e) => setLeaveStart(e.target.value)} required />
                  <input type="date" className="input-field py-1.5 text-xs" value={leaveEnd} onChange={(e) => setLeaveEnd(e.target.value)} required />
                  <input className="input-field py-1.5 text-xs" placeholder="Reason" value={leaveReason} onChange={(e) => setLeaveReason(e.target.value)} />
                  <div className="flex justify-end gap-1.5">
                    <button type="button" onClick={() => setActivePanel(null)} className="btn-secondary py-1 text-xs">Cancel</button>
                    <button type="submit" className="btn-primary py-1 text-xs">Save leave</button>
                  </div>
                </form>
              )}

              {activePanel === "slots" && (
                <form
                  onSubmit={handleGenerateSlots}
                  className="grid grid-cols-2 gap-2 border-b border-[#DCE3E8] bg-[#EBF4F4]/60 px-5 py-3 sm:grid-cols-5"
                >
                  <input type="date" className="input-field py-1.5 text-xs" value={slotDate} onChange={(e) => setSlotDate(e.target.value)} required />
                  <input type="time" className="input-field py-1.5 text-xs" value={slotStart} onChange={(e) => setSlotStart(e.target.value)} required />
                  <input type="time" className="input-field py-1.5 text-xs" value={slotEnd} onChange={(e) => setSlotEnd(e.target.value)} required />
                  <input type="number" min={5} max={240} className="input-field py-1.5 text-xs" value={slotMins} onChange={(e) => setSlotMins(e.target.value)} />
                  <button type="submit" className="btn-primary py-1 text-xs">Add slots</button>
                </form>
              )}

              {activePanel === "addDoc" && (
                <form
                  onSubmit={handleAddDoctor}
                  className="grid grid-cols-1 gap-2 border-b border-[#DCE3E8] bg-[#F6F8F9] px-5 py-3 sm:grid-cols-3"
                >
                  <input className="input-field py-1.5 text-xs" placeholder="Doctor full name" value={newDocName} onChange={(e) => setNewDocName(e.target.value)} required />
                  <select className="input-field py-1.5 text-xs" value={newDocDeptId} onChange={(e) => setNewDocDeptId(e.target.value)}>
                    {directory.departments.map((d) => (
                      <option key={d.id} value={String(d.id)}>{d.name}</option>
                    ))}
                  </select>
                  <div className="flex justify-end gap-1.5">
                    <button type="button" onClick={() => setActivePanel(null)} className="btn-secondary py-1 text-xs">Cancel</button>
                    <button type="submit" className="btn-primary py-1 text-xs">Save doctor</button>
                  </div>
                </form>
              )}

              {activePanel === "addDept" && (
                <form
                  onSubmit={handleAddDepartment}
                  className="flex flex-wrap gap-2 border-b border-[#DCE3E8] bg-[#F6F8F9] px-5 py-3"
                >
                  <input className="input-field flex-1 py-1.5 text-xs" placeholder="Department name (e.g. Orthopedics)" value={newDeptName} onChange={(e) => setNewDeptName(e.target.value)} required />
                  <button type="button" onClick={() => setActivePanel(null)} className="btn-secondary py-1 text-xs">Cancel</button>
                  <button type="submit" className="btn-primary py-1 text-xs">Save department</button>
                </form>
              )}

              {/* Appointments Ledger Table */}
              <div className="flex-1 overflow-x-auto">
                <div className="border-b border-[#DCE3E8] px-5 py-2.5 text-xs font-medium text-[#566573]">
                  Appointments for {selectedDoc.name} ({doctorBookings.length})
                </div>
                {!doctorBookings.length ? (
                  <p className="px-5 py-10 text-sm text-[#566573]">
                    No bookings for this doctor yet.
                  </p>
                ) : (
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-[#DCE3E8] bg-[#F6F8F9] text-xs font-medium text-[#566573]">
                      <tr>
                        <th className="px-5 py-2.5">ID</th>
                        <th className="px-4 py-2.5">Patient</th>
                        <th className="px-4 py-2.5">Time</th>
                        <th className="px-5 py-2.5">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#EDF1F4]">
                      {paginatedBookings.map((b) => {
                        const isSel = selectedBooking?.id === b.id;
                        return (
                          <tr
                            key={b.id}
                            onClick={() => setSelectedBookingId(b.id)}
                            className={`cursor-pointer border-l-[3px] transition-colors ${
                              isSel
                                ? "border-[#0F6E6E] bg-[#EBF4F4]"
                                : "border-transparent hover:bg-[#F6F8F9]"
                            }`}
                          >
                            <td className="px-5 py-3 font-mono text-xs text-[#566573]">
                              #{b.id}
                            </td>
                            <td className="px-4 py-3 font-medium text-[#18222B]">
                              {b.patient_name}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-[#566573] tabular-nums">
                              {b.appointment_date
                                ? new Date(b.appointment_date).toLocaleString("en-IN", {
                                    day: "2-digit",
                                    month: "short",
                                    hour: "2-digit",
                                    minute: "2-digit",
                                  })
                                : "—"}
                            </td>
                            <td className="px-5 py-3">
                              <span
                                className={`inline-block rounded border px-2 py-0.5 text-xs ${
                                  b.status === "Scheduled"
                                    ? "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
                                    : "border-[#DCE3E8] bg-[#F6F8F9] text-[#566573]"
                                }`}
                              >
                                {b.status}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                )}
              </div>
              <Pagination
                page={bookingPage}
                pageSize={BOOKINGS_PAGE_SIZE}
                total={doctorBookings.length}
                onPageChange={setBookingPage}
              />

              {/* Pending Callbacks */}
              {pendingCallbacks.length > 0 && (
                <div className="border-t border-[#DCE3E8]">
                  <div className="border-b border-[#EDF1F4] bg-[#FDF6E9]/60 px-5 py-2 text-xs font-medium text-[#A66300]">
                    Pending callbacks ({pendingCallbacks.length})
                  </div>
                  <div className="divide-y divide-[#EDF1F4]">
                    {pendingCallbacks.slice(0, 5).map((c) => (
                      <div key={c.id} className="flex items-center justify-between gap-3 px-5 py-2.5 text-xs">
                        <div className="min-w-0">
                          <span className="font-medium text-[#18222B]">{c.name || "Caller"}</span>
                          <span className="ml-2 font-mono text-[#566573]">{c.phone_number}</span>
                          {c.reason && <span className="ml-2 text-[#566573]">· {c.reason}</span>}
                        </div>
                        <button
                          type="button"
                          onClick={() => handleCompleteCallback(c.id)}
                          className="btn-secondary shrink-0 px-2.5 py-1 text-xs"
                        >
                          Mark done
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <div className="px-5 py-12 text-sm text-[#566573]">
              Add a doctor to start scheduling appointments.
            </div>
          )}
        </section>

        {/* Zone 3: Selected Appointment Dossier & Timeline */}
        <aside className="flex flex-col lg:col-span-3 lg:min-h-0 lg:overflow-y-auto">
          <div className="border-b border-[#DCE3E8] px-5 py-3">
            <h2 className="text-sm font-semibold text-[#18222B]">
              Appointment details
            </h2>
          </div>

          {selectedBooking ? (
            <div className="space-y-5 p-5 text-sm">
              <dl className="space-y-3">
                <div>
                  <dt className="text-xs text-[#566573]">Reference</dt>
                  <dd className="mt-0.5 font-mono text-xs font-medium text-[#0F6E6E]">
                    APT-{String(selectedBooking.id).padStart(5, "0")}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-[#566573]">Patient</dt>
                  <dd className="mt-0.5 font-medium text-[#18222B]">
                    {selectedBooking.patient_name}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-[#566573]">Doctor</dt>
                  <dd className="mt-0.5 text-[#18222B]">
                    {selectedBooking.doctor_name}
                    <span className="block text-xs text-[#566573]">
                      {selectedBooking.department_name}
                    </span>
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-[#566573]">Date &amp; time</dt>
                  <dd className="mt-0.5 font-mono text-xs text-[#18222B]">
                    {new Date(selectedBooking.appointment_date).toLocaleString("en-IN", {
                      day: "2-digit",
                      month: "short",
                      year: "numeric",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </dd>
                </div>
              </dl>

              {/* Flat vertical rule timeline */}
              <div className="border-t border-[#DCE3E8] pt-4">
                <div className="relative space-y-3.5 pl-5 text-xs text-[#566573]">
                  <div className="absolute bottom-1.5 left-[5px] top-1.5 w-px bg-[#DCE3E8]" />
                  {[
                    "Call answered and patient verified",
                    `Slot reserved with ${selectedBooking.doctor_name}`,
                    selectedBooking.status === "Scheduled"
                      ? "Waiting for patient visit"
                      : `Marked ${selectedBooking.status.toLowerCase()}`,
                  ].map((label, idx) => (
                    <div key={idx} className="relative flex items-start">
                      <span
                        className={`absolute -left-5 mt-1 h-2.5 w-2.5 rounded-full border-2 border-white ${
                          idx < 2 || selectedBooking.status === "Scheduled"
                            ? "bg-[#0F6E6E]"
                            : "bg-[#8A98A5]"
                        }`}
                      />
                      <span>{label}</span>
                    </div>
                  ))}
                </div>
              </div>

              {selectedBooking.status === "Scheduled" && (
                <button
                  type="button"
                  onClick={() => handleCancelBooking(selectedBooking.id)}
                  className="btn-danger w-full justify-center py-2"
                >
                  Cancel appointment
                </button>
              )}
            </div>
          ) : (
            <p className="p-5 text-xs text-[#566573]">
              Select a row in the appointments table to inspect its details.
            </p>
          )}
        </aside>
      </div>
    </div>
  );
}
