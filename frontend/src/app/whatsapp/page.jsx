"use client";

import { useCallback, useEffect, useState } from "react";
import { Copy, Check, Eye, EyeOff, ChevronDown, ChevronRight } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";
import ChannelNumbersPanel from "@/components/ChannelNumbersPanel";

const TOOL_NAME = "send_whatsapp_appointment_update";

const DOMAIN_WA_LABELS = {
  hospital: { contact: "patient", resource: "doctor", booking: "appointment", sampleResource: "Dr. Arjun Mehta" },
  clinic: { contact: "patient", resource: "doctor", booking: "appointment", sampleResource: "Dr. Rahul Verma" },
  dental: { contact: "patient", resource: "dentist", booking: "appointment", sampleResource: "Dr. Meera Iyer" },
  diagnostic_lab: { contact: "patient", resource: "collection bay", booking: "lab test", sampleResource: "Sample Collection Bay 1" },
  salon: { contact: "client", resource: "stylist", booking: "booking", sampleResource: "Riya" },
  real_estate: { contact: "buyer", resource: "agent", booking: "site visit", sampleResource: "Karan Malhotra" },
  customer_support: { contact: "customer", resource: "specialist", booking: "ticket", sampleResource: "Support Team" },
  service_desk: { contact: "requester", resource: "technician", booking: "request", sampleResource: "Tech Support L1" },
  generic: { contact: "customer", resource: "specialist", booking: "booking", sampleResource: "Assigned Specialist" },
};

function defaultTemplatesFor(bookingLabel = "booking") {
  return {
    scheduled: `Hi {{patient_name}}, your ${bookingLabel} with {{doctor_name}} at {{hospital_name}} is confirmed for {{appointment_date}}.`,
    rescheduled: `Hi {{patient_name}}, your ${bookingLabel} with {{doctor_name}} at {{hospital_name}} has been rescheduled to {{appointment_date}}.`,
    cancelled: `Hi {{patient_name}}, your ${bookingLabel} with {{doctor_name}} at {{hospital_name}} on {{appointment_date}} has been cancelled.`,
  };
}

const DEFAULT_TEMPLATES = defaultTemplatesFor("booking");

const VARIABLES = [
  "{{patient_name}}",
  "{{doctor_name}}",
  "{{hospital_name}}",
  "{{appointment_date}}",
];

function storageKey(agentId) {
  return `carevoice-whatsapp-templates-${agentId || "default"}`;
}

function renderTemplate(tpl, vars) {
  return (tpl || "")
    .replaceAll("{{patient_name}}", vars.patient_name || "Raj Kumar")
    .replaceAll("{{doctor_name}}", vars.doctor_name || "Assigned Specialist")
    .replaceAll("{{hospital_name}}", vars.hospital_name || "Your Business")
    .replaceAll("{{appointment_date}}", vars.appointment_date || "Friday at 10:00 AM");
}

function CopyButton({ value, label = "Copy" }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = () => {
    navigator.clipboard?.writeText(value || "");
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <button
      type="button"
      onClick={handleCopy}
      className="btn-secondary shrink-0 px-2.5 py-2 text-xs"
      title={label}
    >
      {copied ? <Check className="h-3.5 w-3.5 text-[#0F6E6E]" /> : <Copy className="h-3.5 w-3.5" />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

export default function WhatsAppPage() {
  const { toast } = useToast();
  const [agent, setAgent] = useState(null);
  const [toolRecord, setToolRecord] = useState(null);
  const [toolEnabled, setToolEnabled] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  // Per-clinic WhatsApp Business settings (Meta Cloud API or Twilio)
  const [waEnabled, setWaEnabled] = useState(false);
  const [waProvider, setWaProvider] = useState("meta");
  const [phoneNumberId, setPhoneNumberId] = useState("");
  const [businessAccountId, setBusinessAccountId] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [verifyToken, setVerifyToken] = useState("");
  const [twilioSid, setTwilioSid] = useState("");
  const [twilioToken, setTwilioToken] = useState("");
  const [twilioFrom, setTwilioFrom] = useState("whatsapp:+14155238886");
  const [showToken, setShowToken] = useState(false);
  const [showVerify, setShowVerify] = useState(false);
  const [configured, setConfigured] = useState(false);
  const [testingConn, setTestingConn] = useState(false);
  const [connResult, setConnResult] = useState(null);

  // Templates
  const [templates, setTemplates] = useState(DEFAULT_TEMPLATES);
  const [activeTab, setActiveTab] = useState("scheduled");

  // Simplified test form
  const [testPhone, setTestPhone] = useState("");
  const [showSample, setShowSample] = useState(false);
  const [testPatient, setTestPatient] = useState("Raj Kumar");
  const [testDoctor, setTestDoctor] = useState("Assigned Specialist");
  const [testDate, setTestDate] = useState("Friday at 10:00 AM");
  const [sending, setSending] = useState(false);
  const [sendResult, setSendResult] = useState(null);

  const webhookUrl =
    typeof window !== "undefined"
      ? `${window.location.origin}/webhooks/whatsapp`
      : "https://yourapp.com/webhooks/whatsapp";

  const loadState = useCallback(async () => {
    setLoading(true);
    try {
      const [agents, integrations] = await Promise.all([
        apiFetch("/api/agents"),
        apiFetch("/api/integrations"),
      ]);
      const current = agents.find((a) => a.is_active) || agents[0] || null;
      setAgent(current);

      const wa = integrations?.whatsapp;
      if (wa) {
        setWaEnabled(Boolean(wa.enabled));
        setConfigured(Boolean(wa.configured));
        setWaProvider(wa.config?.provider || "meta");
        setPhoneNumberId(wa.config?.phone_number_id || "");
        setBusinessAccountId(wa.config?.business_account_id || "");
        setAccessToken(wa.config?.access_token || "");
        setVerifyToken(wa.config?.verify_token || "");
        setTwilioSid(wa.config?.twilio_account_sid || "");
        setTwilioToken(wa.config?.twilio_auth_token || "");
        setTwilioFrom(wa.config?.twilio_from_number || "whatsapp:+14155238886");
      }

      if (current) {
        const curPack = (current.domain_pack || current.business_type || "generic").toLowerCase();
        const curLabels = DOMAIN_WA_LABELS[curPack] || DOMAIN_WA_LABELS.generic;
        const domainDefaults = defaultTemplatesFor(curLabels.booking);
        setTestDoctor(curLabels.sampleResource);
        const saved = localStorage.getItem(storageKey(current.id));
        if (saved) {
          try {
            setTemplates({ ...domainDefaults, ...JSON.parse(saved) });
          } catch {
            setTemplates(domainDefaults);
          }
        } else {
          setTemplates(domainDefaults);
        }
        const tools = await apiFetch(`/api/agents/${current.id}/tools`);
        const waTool = tools.find((t) => t.name === TOOL_NAME) || null;
        setToolRecord(waTool);
        setToolEnabled(Boolean(waTool && waTool.enabled));
      }
    } catch (err) {
      toast(`Could not load WhatsApp settings: ${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    loadState();
  }, [loadState]);

  const buildToolDescription = (tpls, hospitalName) =>
    `Send a WhatsApp message after an appointment is scheduled, rescheduled, or cancelled at ${hospitalName}. ` +
    `Fill patient_name, doctor_name, hospital_name, and appointment_date automatically from the call. ` +
    `Templates: scheduled="${tpls.scheduled}" | rescheduled="${tpls.rescheduled}" | cancelled="${tpls.cancelled}".`;

  const syncTool = async (nextEnabled, nextTemplates) => {
    if (!agent) {
      toast("Create an active receptionist first.", "error");
      return;
    }
    setSaving(true);
    try {
      localStorage.setItem(storageKey(agent.id), JSON.stringify(nextTemplates));
      if (nextEnabled) {
        const description = buildToolDescription(nextTemplates, agent.business_name);
        if (toolRecord) {
          const updated = await apiFetch(`/api/tools/${toolRecord.id}`, {
            method: "PATCH",
            body: JSON.stringify({ enabled: true, description }),
          });
          setToolRecord(updated);
        } else {
          const created = await apiFetch(`/api/agents/${agent.id}/tools`, {
            method: "POST",
            body: JSON.stringify({
              name: TOOL_NAME,
              method: "POST",
              description,
              url: "http://127.0.0.1:7860/api/whatsapp/send",
              timeout_seconds: 10,
              enabled: true,
              parameters: [
                { name: "event", type: "string", description: "One of: scheduled, rescheduled, cancelled", required: true },
                { name: "phone_number", type: "string", description: "Patient 10-digit WhatsApp mobile number", required: true },
                { name: "patient_name", type: "string", description: "Patient full name", required: true },
                { name: "doctor_name", type: "string", description: "Doctor full name with Dr.", required: false },
                { name: "appointment_date", type: "string", description: "Readable date and time", required: false },
                { name: "message", type: "string", description: "Rendered message from template", required: false },
              ],
            }),
          });
          setToolRecord(created);
        }
        setToolEnabled(true);
        toast("Saved and attached to your receptionist.", "success");
      } else {
        if (toolRecord) {
          await apiFetch(`/api/tools/${toolRecord.id}`, { method: "DELETE" });
          setToolRecord(null);
        }
        setToolEnabled(false);
        toast("WhatsApp tool removed from your receptionist.", "info");
      }
    } catch (err) {
      toast(err.message, "error");
    } finally {
      setSaving(false);
    }
  };

  const handleSaveAndTestConnection = async (e) => {
    e.preventDefault();
    setTestingConn(true);
    setConnResult(null);
    try {
      const saved = await apiFetch("/api/integrations/whatsapp", {
        method: "PUT",
        body: JSON.stringify({
          enabled: waEnabled,
          config: {
            provider: waProvider,
            phone_number_id: phoneNumberId,
            business_account_id: businessAccountId,
            access_token: accessToken,
            verify_token: verifyToken,
            twilio_account_sid: twilioSid,
            twilio_auth_token: twilioToken,
            twilio_from_number: twilioFrom,
          },
        }),
      });
      setConfigured(Boolean(saved.configured));
      setVerifyToken(saved.config?.verify_token || verifyToken);

      const test = await apiFetch("/api/integrations/whatsapp/test", { method: "POST" });
      setConnResult(test);
      if (test.ok) {
        toast("WhatsApp account saved and verified.", "success");
      } else {
        toast(test.message, "error");
      }
    } catch (err) {
      setConnResult({ ok: false, message: err.message });
      toast(err.message, "error");
    } finally {
      setTestingConn(false);
    }
  };

  const handleSendTest = async (e) => {
    e.preventDefault();
    setSending(true);
    setSendResult(null);
    try {
      const rendered = renderTemplate(templates[activeTab], {
        patient_name: testPatient,
        doctor_name: testDoctor,
        hospital_name: agent?.business_name || "Your Business",
        appointment_date: testDate,
      });
      const res = await apiFetch("/api/whatsapp/send", {
        method: "POST",
        body: JSON.stringify({
          event: activeTab,
          phone_number: testPhone,
          patient_name: testPatient,
          doctor_name: testDoctor,
          appointment_date: testDate,
          message: rendered,
        }),
      });
      setSendResult(res);
      toast(`Test ${activeTab} message sent.`, "success");
    } catch (err) {
      setSendResult({ ok: false, error: err.message });
      toast(err.message, "error");
    } finally {
      setSending(false);
    }
  };

  const previewText = renderTemplate(templates[activeTab], {
    patient_name: testPatient,
    doctor_name: testDoctor,
    hospital_name: agent?.business_name || "Your Business",
    appointment_date: testDate,
  });

  const pack = (agent?.domain_pack || agent?.business_type || "generic").toLowerCase();
  const waLabels = DOMAIN_WA_LABELS[pack] || DOMAIN_WA_LABELS.generic;
  const variableChips = [
    { token: "{{patient_name}}", label: `${waLabels.contact} name` },
    { token: "{{doctor_name}}", label: `${waLabels.resource} name` },
    { token: "{{hospital_name}}", label: "business name" },
    { token: "{{appointment_date}}", label: "date & time" },
  ];

  const isConnected = waEnabled && configured;

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#18222B]">
            WhatsApp
          </h1>
          <p className="mt-1 max-w-[65ch] text-sm text-[#566573]">
            Connect your business&apos;s WhatsApp account and edit the messages {agent?.agent_name || "your agent"} sends after {waLabels.booking}s.
          </p>
        </div>

        <label className="inline-flex cursor-pointer items-center gap-2.5 rounded border border-[#DCE3E8] bg-white px-3.5 py-2 text-sm">
          <input
            type="checkbox"
            checked={toolEnabled}
            disabled={loading || saving || !agent}
            onChange={() => syncTool(!toolEnabled, templates)}
            className="h-4 w-4 accent-[#0F6E6E]"
          />
          <span className="font-medium text-[#18222B]">
            {toolEnabled ? "Attached to " + (agent?.agent_name || "agent") : "Attach to agent"}
          </span>
        </label>
      </div>

      {/* Friendly status banner */}
      <div
        className={`flex flex-wrap items-center justify-between gap-2 rounded border px-4 py-3 text-sm ${
          isConnected
            ? "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
            : "border-[#E5C99A] bg-[#FDF6E9] text-[#A66300]"
        }`}
      >
        <span>
          {isConnected
            ? `Connected to ${agent?.business_name || "your business"} WhatsApp${toolEnabled ? ` · Attached to ${agent?.agent_name}` : ""}`
            : "WhatsApp not connected — complete setup below to enable sending."}
        </span>
        <span className="rounded border border-current/25 px-2 py-0.5 text-xs font-medium">
          {isConnected ? "Connected" : "Not connected"}
        </span>
      </div>

      {/* 1. WhatsApp Account Connection Card (per-clinic) */}
      <form onSubmit={handleSaveAndTestConnection} className="sheet space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#DCE3E8] pb-3">
          <div>
            <h2 className="text-base font-semibold text-[#18222B]">
              WhatsApp account connection
            </h2>
            <p className="text-xs text-[#566573]">
              {waProvider === "twilio"
                ? "Enter your Twilio Account SID, Auth Token, and WhatsApp sender number."
                : "Enter the credentials from Meta Business Suite → WhatsApp Manager."}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <div className="inline-flex rounded border border-[#DCE3E8] bg-[#F4F6F8] p-0.5 text-xs font-medium">
              <button
                type="button"
                onClick={() => setWaProvider("meta")}
                className={`rounded px-2.5 py-1 transition ${waProvider === "meta" ? "bg-white text-[#18222B] shadow-sm" : "text-[#566573]"}`}
              >
                Meta Cloud API
              </button>
              <button
                type="button"
                onClick={() => setWaProvider("twilio")}
                className={`rounded px-2.5 py-1 transition ${waProvider === "twilio" ? "bg-white text-[#18222B] shadow-sm" : "text-[#566573]"}`}
              >
                Twilio
              </button>
            </div>
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-[#18222B]">
              <input
                type="checkbox"
                checked={waEnabled}
                onChange={(e) => setWaEnabled(e.target.checked)}
                className="h-4 w-4 accent-[#0F6E6E]"
              />
              Enable WhatsApp
            </label>
          </div>
        </div>

        {waProvider === "twilio" ? (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Twilio Account SID *
              </label>
              <input
                className="input-field font-mono text-xs"
                placeholder="ACxxxxxxxxxxxxxxxxxxxxxxxx"
                value={twilioSid}
                onChange={(e) => setTwilioSid(e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Twilio WhatsApp From Number *
              </label>
              <input
                className="input-field font-mono text-xs"
                placeholder="whatsapp:+14155238886"
                value={twilioFrom}
                onChange={(e) => setTwilioFrom(e.target.value)}
              />
            </div>
            <div className="sm:col-span-2">
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Twilio Auth Token *
              </label>
              <div className="relative flex items-center">
                <input
                  type={showToken ? "text" : "password"}
                  className="input-field pr-9 font-mono text-xs"
                  placeholder="Your Twilio Auth Token"
                  value={twilioToken}
                  onChange={(e) => setTwilioToken(e.target.value)}
                />
                <button
                  type="button"
                  onClick={() => setShowToken((v) => !v)}
                  className="absolute right-2.5 text-[#566573] hover:text-[#18222B]"
                  aria-label="Toggle auth token visibility"
                >
                  {showToken ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>
          </div>
        ) : null}

        <div className={`grid grid-cols-1 gap-4 sm:grid-cols-2 ${waProvider === "twilio" ? "hidden" : ""}`}>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Phone Number ID *
            </label>
            <input
              className="input-field font-mono text-xs"
              placeholder="109876543210987"
              value={phoneNumberId}
              onChange={(e) => setPhoneNumberId(e.target.value)}
            />
            <p className="mt-1 text-xs text-[#566573]">
              Sender ID from Meta WhatsApp Manager (not the phone number itself).
            </p>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Business Account ID (WABA ID) *
            </label>
            <input
              className="input-field font-mono text-xs"
              placeholder="102938475612345"
              value={businessAccountId}
              onChange={(e) => setBusinessAccountId(e.target.value)}
            />
            <p className="mt-1 text-xs text-[#566573]">
              Found in Meta Business Suite → WhatsApp Accounts.
            </p>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Access Token *
            </label>
            <div className="relative flex items-center">
              <input
                type={showToken ? "text" : "password"}
                className="input-field pr-9 font-mono text-xs"
                placeholder="EAAG…"
                value={accessToken}
                onChange={(e) => setAccessToken(e.target.value)}
              />
              <button
                type="button"
                onClick={() => setShowToken((v) => !v)}
                className="absolute right-2.5 text-[#566573] hover:text-[#18222B]"
                aria-label="Toggle access token visibility"
              >
                {showToken ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              </button>
            </div>
            <p className="mt-1 text-xs text-[#566573]">
              Permanent System User token from Meta Business Suite.
            </p>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Webhook Verify Token
            </label>
            <div className="flex gap-2">
              <div className="relative flex flex-1 items-center">
                <input
                  type={showVerify ? "text" : "password"}
                  className="input-field pr-9 font-mono text-xs"
                  value={verifyToken}
                  onChange={(e) => setVerifyToken(e.target.value)}
                />
                <button
                  type="button"
                  onClick={() => setShowVerify((v) => !v)}
                  className="absolute right-2.5 text-[#566573] hover:text-[#18222B]"
                  aria-label="Toggle verify token visibility"
                >
                  {showVerify ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                </button>
              </div>
              <CopyButton value={verifyToken} label="Copy verify token" />
            </div>
            <p className="mt-1 text-xs text-[#566573]">
              Paste into Meta when verifying your webhook.
            </p>
          </div>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-[#18222B]">
            Webhook Callback URL (read-only)
          </label>
          <div className="flex gap-2">
            <input
              readOnly
              className="input-field bg-[#F6F8F9] font-mono text-xs text-[#566573]"
              value={webhookUrl}
            />
            <CopyButton value={webhookUrl} label="Copy webhook URL" />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#DCE3E8] pt-3">
          <div className="text-xs">
            {connResult && (
              <span className={connResult.ok ? "text-[#0F6E6E]" : "text-[#A82A2A]"}>
                {connResult.message}
              </span>
            )}
          </div>
          <button type="submit" disabled={testingConn} className="btn-primary">
            {testingConn ? "Testing…" : "Save & test connection"}
          </button>
        </div>
      </form>

      {/* Bottom split: Templates (left) + Simplified Test Send (right) */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* 2. Message Templates */}
        <section className="sheet space-y-4 p-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#DCE3E8] pb-3">
            <h2 className="text-base font-semibold text-[#18222B]">
              Message templates
            </h2>
            <div className="flex gap-4">
              {["scheduled", "rescheduled", "cancelled"].map((evt) => (
                <button
                  key={evt}
                  type="button"
                  onClick={() => setActiveTab(evt)}
                  className={`border-b-2 pb-1 text-xs font-medium capitalize transition-colors ${
                    activeTab === evt
                      ? "border-[#0F6E6E] text-[#0F6E6E]"
                      : "border-transparent text-[#566573] hover:text-[#18222B]"
                  }`}
                >
                  {evt}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium capitalize text-[#18222B]">
              {activeTab} {waLabels.booking} message
            </label>
            <textarea
              rows={3}
              className="input-field leading-relaxed"
              value={templates[activeTab]}
              onChange={(e) =>
                setTemplates((prev) => ({ ...prev, [activeTab]: e.target.value }))
              }
            />
          </div>

          <div className="space-y-2">
            <p className="text-xs text-[#566573]">
              Auto-filled by {agent?.agent_name || "the AI"} during calls — click a tag to insert it.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {variableChips.map(({ token, label }) => (
                <button
                  key={token}
                  type="button"
                  onClick={() =>
                    setTemplates((prev) => ({
                      ...prev,
                      [activeTab]: `${prev[activeTab]}${prev[activeTab].endsWith(" ") ? "" : " "}${token}`,
                    }))
                  }
                  className="rounded border border-[#DCE3E8] bg-[#F6F8F9] px-2 py-0.5 text-xs capitalize text-[#0F6E6E] hover:border-[#0F6E6E]"
                >
                  + {label}
                </button>
              ))}
            </div>
          </div>

          <div className="rounded border border-[#DCE3E8] bg-[#F6F8F9] p-3.5">
            <div className="mb-1 text-xs font-medium text-[#566573]">Preview</div>
            <p className="text-sm leading-relaxed text-[#18222B]">{previewText}</p>
          </div>

          <div className="flex justify-end">
            <button
              type="button"
              disabled={saving || !agent}
              onClick={() => syncTool(toolEnabled, templates)}
              className="btn-primary"
            >
              {saving ? "Saving…" : "Save templates"}
            </button>
          </div>
        </section>

        {/* 3. Simplified Send Test Notification */}
        <form onSubmit={handleSendTest} className="sheet space-y-4 p-5 lg:col-span-5">
          <div className="border-b border-[#DCE3E8] pb-3">
            <h2 className="text-base font-semibold text-[#18222B]">
              Send test message
            </h2>
            <p className="mt-0.5 text-xs text-[#566573]">
              Uses sample data for the test. During live calls, {agent?.agent_name || "the AI"} fills {waLabels.contact} name, {waLabels.resource}, business name, and date automatically.
            </p>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Recipient WhatsApp number *
            </label>
            <input
              className="input-field font-mono"
              placeholder="9876543210"
              value={testPhone}
              onChange={(e) => setTestPhone(e.target.value)}
              required
            />
          </div>

          <div>
            <button
              type="button"
              onClick={() => setShowSample((v) => !v)}
              className="inline-flex items-center gap-1 text-xs font-medium text-[#0F6E6E] hover:underline"
            >
              {showSample ? (
                <ChevronDown className="h-3.5 w-3.5" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" />
              )}
              Edit sample values
            </button>
            {showSample && (
              <div className="mt-3 space-y-2.5 rounded border border-[#DCE3E8] bg-[#F6F8F9] p-3">
                <div>
                  <label className="mb-1 block text-xs capitalize text-[#566573]">Sample {waLabels.contact} name</label>
                  <input className="input-field py-1.5 text-xs" value={testPatient} onChange={(e) => setTestPatient(e.target.value)} />
                </div>
                <div>
                  <label className="mb-1 block text-xs capitalize text-[#566573]">Sample {waLabels.resource} name</label>
                  <input className="input-field py-1.5 text-xs" value={testDoctor} onChange={(e) => setTestDoctor(e.target.value)} />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-[#566573]">Sample date &amp; time</label>
                  <input className="input-field py-1.5 text-xs" value={testDate} onChange={(e) => setTestDate(e.target.value)} />
                </div>
              </div>
            )}
          </div>

          <button type="submit" disabled={sending} className="btn-primary w-full">
            {sending ? "Sending…" : `Send test (${activeTab})`}
          </button>

          {sendResult && (
            <div
              className={`rounded border px-3 py-2 text-xs ${
                sendResult.ok
                  ? "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
                  : "border-[#E6C5C5] bg-[#FDF5F5] text-[#A82A2A]"
              }`}
            >
              {sendResult.ok
                ? `Prepared for ${sendResult.to}: “${sendResult.message}”`
                : sendResult.error}
            </div>
          )}
        </form>
      </div>

      <section className="mt-6 rounded-lg border border-[#DCE3E8] bg-white p-5">
        <h2 className="mb-1 text-sm font-semibold text-[#18222B]">WhatsApp Number Routing</h2>
        <p className="mb-4 text-xs text-[#566573]">
          Map your WhatsApp business number to this agent so incoming messages route to the right business.
        </p>
        <ChannelNumbersPanel agent={agent} />
      </section>
    </div>
  );
}
