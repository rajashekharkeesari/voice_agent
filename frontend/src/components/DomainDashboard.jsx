"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { PhoneCall, Settings2 } from "lucide-react";
import { apiFetch } from "@/lib/api";

const DOMAIN_LABELS = {
  salon: { resource: "Stylists", service: "Treatments", booking: "Bookings", catalog: "Products", subtitle: "Hair, skin & grooming schedule" },
  real_estate: { resource: "Agents", service: "Viewings", booking: "Site Visits", catalog: "Property Listings", subtitle: "Listings, site visits & buyer callbacks" },
  dental: { resource: "Dentists", service: "Treatments", booking: "Appointments", catalog: "Catalog", subtitle: "Dental chairs, treatments & bookings" },
  diagnostic_lab: { resource: "Collection Bays", service: "Packages", booking: "Test Bookings", catalog: "Lab Tests", subtitle: "Test catalog, fasting slots & reports" },
  customer_support: { resource: "Specialists", service: "Topics", booking: "Tickets", catalog: "Help Articles", subtitle: "Policies, FAQs & callback requests" },
  service_desk: { resource: "Specialists", service: "Services", booking: "Requests", catalog: "Resources", subtitle: "Service intake, tickets & callbacks" },
  generic: { resource: "Specialists", service: "Services", booking: "Requests", catalog: "Catalog", subtitle: "Business overview & requests" },
};

export default function DomainDashboard({ agent }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  const pack = (agent?.domain_pack || agent?.business_type || "generic").toLowerCase();
  const labels = DOMAIN_LABELS[pack] || DOMAIN_LABELS.generic;

  useEffect(() => {
    if (!agent?.id) return;
    setLoading(true);
    apiFetch(`/api/agents/${agent.id}/dashboard`)
      .then((d) => setData(d))
      .catch(() => setData(null))
      .finally(() => setLoading(false));
  }, [agent?.id]);

  if (loading) {
    return <p className="py-16 text-center text-sm text-[#566573]">Loading {agent?.business_name} dashboard…</p>;
  }

  const stats = data?.stats || {};
  const isSupport = pack === "customer_support";
  const hasCatalog = pack === "real_estate" || pack === "diagnostic_lab" || pack === "customer_support" || (data?.catalog?.length > 0);

  return (
    <div className="space-y-6 p-4 sm:p-6">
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
            <Settings2 className="h-3.5 w-3.5" /> Manage Data &amp; Tools
          </Link>
          <Link href="/call" className="btn-primary inline-flex items-center gap-1.5 text-xs">
            <PhoneCall className="h-3.5 w-3.5" /> Test Call {agent.agent_name}
          </Link>
        </div>
      </div>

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
          <h2 className="mb-3 text-sm font-semibold text-[#18222B]">
            {hasCatalog ? labels.catalog : labels.resource}
          </h2>
          {hasCatalog ? (
            data?.catalog?.length ? (
              <div className="space-y-2">
                {data.catalog.map((item) => (
                  <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-[#E6ECEF] bg-[#F8FAFB] px-3 py-2 text-xs">
                    <div>
                      <div className="font-medium text-[#18222B]">{item.title}</div>
                      <div className="text-[#566573]">{[item.locality, item.category].filter(Boolean).join(" · ")}</div>
                    </div>
                    {item.price > 0 && <span className="font-semibold text-[#0F6E6E]">₹{Number(item.price).toLocaleString("en-IN")}</span>}
                  </div>
                ))}
              </div>
            ) : <p className="text-xs text-[#566573]">No items added yet.</p>
          ) : data?.resources?.length ? (
            <div className="space-y-2">
              {data.resources.map((r) => (
                <div key={r.id} className="flex items-center justify-between rounded border border-[#E6ECEF] bg-[#F8FAFB] px-3 py-2 text-xs">
                  <span className="font-medium text-[#18222B]">{r.name}</span>
                  <span className="text-[#0F6E6E]">{r.available_slots} free slots</span>
                </div>
              ))}
            </div>
          ) : <p className="text-xs text-[#566573]">No {labels.resource.toLowerCase()} added yet.</p>}
        </section>

        {/* Services OR Callbacks */}
        <section className="rounded-lg border border-[#DCE3E8] bg-white p-4">
          <h2 className="mb-3 text-sm font-semibold text-[#18222B]">
            {isSupport ? "Callbacks & Escalations" : labels.service}
          </h2>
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
                <div key={s.id} className="flex items-center justify-between rounded border border-[#E6ECEF] bg-[#F8FAFB] px-3 py-2 text-xs">
                  <span className="font-medium text-[#18222B]">{s.name} <span className="text-[#566573]">· {s.duration_minutes}m</span></span>
                  <span className="font-semibold text-[#0F6E6E]">₹{Number(s.price).toLocaleString("en-IN")}</span>
                </div>
              ))}
            </div>
          ) : <p className="text-xs text-[#566573]">No {labels.service.toLowerCase()} added yet.</p>}
        </section>
      </div>

      {/* Recent Bookings (for booking domains) */}
      {!isSupport && (
        <section className="rounded-lg border border-[#DCE3E8] bg-white p-4">
          <h2 className="mb-3 text-sm font-semibold text-[#18222B]">Recent {labels.booking}</h2>
          {data?.bookings?.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#DCE3E8] text-[#566573]">
                  <tr>
                    <th className="py-2 pr-3">Caller</th>
                    <th className="py-2 pr-3">{labels.resource}</th>
                    <th className="py-2 pr-3">Date</th>
                    <th className="py-2">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {data.bookings.map((b) => (
                    <tr key={b.id} className="border-b border-[#F0F4F6]">
                      <td className="py-2 pr-3 font-medium text-[#18222B]">{b.contact_name}</td>
                      <td className="py-2 pr-3 text-[#566573]">{b.resource_name}</td>
                      <td className="py-2 pr-3 text-[#566573]">{(b.booking_date || "").slice(0, 16).replace("T", " ")}</td>
                      <td className="py-2 text-[#0F6E6E]">{b.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="text-xs text-[#566573]">No {labels.booking.toLowerCase()} yet.</p>}
        </section>
      )}
    </div>
  );
}
