"use client";

import { useCallback, useEffect, useState } from "react";
import { Copy, Check, Eye, EyeOff } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";
import { useAppShell } from "@/components/AppShell";
import ChannelNumbersPanel from "@/components/ChannelNumbersPanel";
import OutboundCampaignsPanel from "@/components/OutboundCampaignsPanel";

const PROVIDERS = ["LiveKit SIP", "Twilio", "Exotel", "Custom"];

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

export default function TelephonyPage() {
  const { toast } = useToast();
  const { activeAgent } = useAppShell();
  const [loading, setLoading] = useState(true);
  const [sysStatus, setSysStatus] = useState(null);

  // Inbound (essential fields)
  const [inEnabled, setInEnabled] = useState(false);
  const [inPhone, setInPhone] = useState("");
  const [inSecret, setInSecret] = useState("");
  const [showInSecret, setShowInSecret] = useState(false);
  const [inConfigured, setInConfigured] = useState(false);
  const [inResult, setInResult] = useState(null);
  const [inSaving, setInSaving] = useState(false);

  // Outbound (essential fields)
  const [outEnabled, setOutEnabled] = useState(false);
  const [outProvider, setOutProvider] = useState("LiveKit SIP");
  const [outAccountId, setOutAccountId] = useState("");
  const [outApiKey, setOutApiKey] = useState("");
  const [showOutKey, setShowOutKey] = useState(false);
  const [outSender, setOutSender] = useState("");
  const [outConfigured, setOutConfigured] = useState(false);
  const [outResult, setOutResult] = useState(null);
  const [outSaving, setOutSaving] = useState(false);

  // Dialer & Reminders
  const [toNumber, setToNumber] = useState("");
  const [purpose, setPurpose] = useState("Appointment reminder");
  const [dialing, setDialing] = useState(false);
  const [dialResult, setDialResult] = useState(null);
  const [runningReminders, setRunningReminders] = useState(false);

  // Human handoff / warm transfer
  const [transferRoom, setTransferRoom] = useState("");
  const [transferIdentity, setTransferIdentity] = useState("");
  const [transferTarget, setTransferTarget] = useState("");
  const [showAdvancedTransfer, setShowAdvancedTransfer] = useState(false);
  const [transferring, setTransferring] = useState(false);
  const [transferMsg, setTransferMsg] = useState("");

  const inboundWebhookUrl =
    typeof window !== "undefined"
      ? `${window.location.origin}/webhooks/inbound`
      : "https://yourapp.com/webhooks/inbound";

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [status, integrations] = await Promise.all([
        apiFetch("/api/telephony/status"),
        apiFetch("/api/integrations"),
      ]);
      setSysStatus(status);

      const inCfg = integrations?.inbound;
      if (inCfg) {
        setInEnabled(Boolean(inCfg.enabled));
        setInConfigured(Boolean(inCfg.configured));
        setInPhone(inCfg.config?.phone_number || "");
        setInSecret(inCfg.config?.verify_token || "");
      }

      const outCfg = integrations?.outbound;
      if (outCfg) {
        setOutEnabled(Boolean(outCfg.enabled));
        setOutConfigured(Boolean(outCfg.configured));
        setOutProvider(outCfg.config?.provider || "LiveKit SIP");
        setOutAccountId(outCfg.config?.account_id || "");
        setOutApiKey(outCfg.config?.api_key || "");
        setOutSender(outCfg.config?.sender_id || "");
      }
    } catch (err) {
      toast(`Could not load phone settings: ${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleSaveInbound = async (e) => {
    e.preventDefault();
    setInSaving(true);
    setInResult(null);
    try {
      const saved = await apiFetch("/api/integrations/inbound", {
        method: "PUT",
        body: JSON.stringify({
          enabled: inEnabled,
          config: { phone_number: inPhone, verify_token: inSecret },
        }),
      });
      setInConfigured(Boolean(saved.configured));
      setInSecret(saved.config?.verify_token || inSecret);
      const test = await apiFetch("/api/integrations/inbound/test", { method: "POST" });
      setInResult(test);
      toast(test.message, test.ok ? "success" : "error");
    } catch (err) {
      setInResult({ ok: false, message: err.message });
      toast(err.message, "error");
    } finally {
      setInSaving(false);
    }
  };

  const handleSaveOutbound = async (e) => {
    e.preventDefault();
    setOutSaving(true);
    setOutResult(null);
    try {
      const saved = await apiFetch("/api/integrations/outbound", {
        method: "PUT",
        body: JSON.stringify({
          enabled: outEnabled,
          config: {
            provider: outProvider,
            account_id: outAccountId,
            api_key: outApiKey,
            sender_id: outSender,
          },
        }),
      });
      setOutConfigured(Boolean(saved.configured));
      const test = await apiFetch("/api/integrations/outbound/test", { method: "POST" });
      setOutResult(test);
      toast(test.message, test.ok ? "success" : "error");
    } catch (err) {
      setOutResult({ ok: false, message: err.message });
      toast(err.message, "error");
    } finally {
      setOutSaving(false);
    }
  };

  const handleOutboundCall = async (e) => {
    e.preventDefault();
    setDialing(true);
    setDialResult(null);
    try {
      const res = await apiFetch("/api/telephony/outbound", {
        method: "POST",
        body: JSON.stringify({ to_number: toNumber, purpose }),
      });
      setDialResult(res);
      toast(res.ok ? `Calling ${res.to}` : res.error || "Could not place call.", res.ok ? "success" : "error");
    } catch (err) {
      setDialResult({ ok: false, error: err.message });
      toast(err.message, "error");
    } finally {
      setDialing(false);
    }
  };

  const handleRunReminders = async () => {
    setRunningReminders(true);
    try {
      const res = await apiFetch("/api/reminders/run", { method: "POST" });
      toast(`Reminders run: ${res.sent ?? res.processed ?? 0} processed.`, "success");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      setRunningReminders(false);
    }
  };

  const handleTransfer = async (e) => {
    e.preventDefault();
    setTransferring(true);
    setTransferMsg("");
    try {
      const qs = new URLSearchParams({
        room_name: transferRoom,
        participant_identity: transferIdentity,
        target_number: transferTarget,
        reason: "Manual warm transfer from Phone & SIP",
      }).toString();
      const res = await apiFetch(`/api/telephony/transfer?${qs}`, { method: "POST" });
      setTransferMsg(res.message || (res.ok ? "Transferred." : "Transfer failed."));
      toast(res.message || "Done", res.ok ? "success" : "error");
    } catch (err) {
      setTransferMsg(err.message);
      toast(err.message, "error");
    } finally {
      setTransferring(false);
    }
  };

  const inboundConnected = inEnabled && inConfigured;
  const outboundConnected = outEnabled && outConfigured;

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-4 sm:p-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-[#18222B]">
          Phone &amp; SIP
        </h1>
        <p className="mt-1 max-w-[65ch] text-sm text-[#566573]">
          Configure incoming and outgoing phone lines for your voice agents.
        </p>
      </div>

      {/* 1. Inbound Integration (essential fields) */}
      <form onSubmit={handleSaveInbound} className="sheet space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#DCE3E8] pb-3">
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-semibold text-[#18222B]">Inbound calls</h2>
            <span
              className={`rounded border px-2 py-0.5 text-xs font-medium ${
                inboundConnected
                  ? "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
                  : "border-[#E5C99A] bg-[#FDF6E9] text-[#A66300]"
              }`}
            >
              {inboundConnected ? "Connected" : "Not configured"}
            </span>
          </div>
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-[#18222B]">
            <input
              type="checkbox"
              checked={inEnabled}
              onChange={(e) => setInEnabled(e.target.checked)}
              className="h-4 w-4 accent-[#0F6E6E]"
            />
            Enable Inbound
          </label>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Phone Number / Channel ID *
            </label>
            <input
              className="input-field font-mono text-xs"
              placeholder="+91 98765 43210"
              value={inPhone}
              onChange={(e) => setInPhone(e.target.value)}
            />
            <p className="mt-1 text-xs text-[#566573]">
              Number receiving incoming calls or messages.
            </p>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Secret / Verify Token
            </label>
            <div className="flex gap-2">
              <div className="relative flex flex-1 items-center">
                <input
                  type={showInSecret ? "text" : "password"}
                  className="input-field pr-9 font-mono text-xs"
                  value={inSecret}
                  onChange={(e) => setInSecret(e.target.value)}
                />
                <button
                  type="button"
                  onClick={() => setShowInSecret((v) => !v)}
                  className="absolute right-2.5 text-[#566573] hover:text-[#18222B]"
                  aria-label="Toggle secret visibility"
                >
                  {showInSecret ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                </button>
              </div>
              <CopyButton value={inSecret} label="Copy secret" />
            </div>
            <p className="mt-1 text-xs text-[#566573]">
              Confirms incoming requests are from your provider.
            </p>
          </div>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-[#18222B]">
            Webhook URL (read-only)
          </label>
          <div className="flex gap-2">
            <input
              readOnly
              className="input-field bg-[#F6F8F9] font-mono text-xs text-[#566573]"
              value={inboundWebhookUrl}
            />
            <CopyButton value={inboundWebhookUrl} label="Copy webhook URL" />
          </div>
          <p className="mt-1 text-xs text-[#566573]">
            Paste this URL into your provider&apos;s dashboard.
          </p>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#DCE3E8] pt-3">
          <div className="text-xs">
            {inResult && (
              <span className={inResult.ok ? "text-[#0F6E6E]" : "text-[#A82A2A]"}>
                {inResult.message}
              </span>
            )}
          </div>
          <button type="submit" disabled={inSaving || loading} className="btn-primary">
            {inSaving ? "Testing…" : "Save & test connection"}
          </button>
        </div>
      </form>

      {/* 2. Outbound Integration (essential fields) */}
      <form onSubmit={handleSaveOutbound} className="sheet space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#DCE3E8] pb-3">
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-semibold text-[#18222B]">Outbound calls</h2>
            <span
              className={`rounded border px-2 py-0.5 text-xs font-medium ${
                outboundConnected
                  ? "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
                  : "border-[#E5C99A] bg-[#FDF6E9] text-[#A66300]"
              }`}
            >
              {outboundConnected ? "Connected" : "Not configured"}
            </span>
          </div>
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-[#18222B]">
            <input
              type="checkbox"
              checked={outEnabled}
              onChange={(e) => setOutEnabled(e.target.checked)}
              className="h-4 w-4 accent-[#0F6E6E]"
            />
            Enable Outbound
          </label>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Provider *
            </label>
            <select
              className="input-field text-xs"
              value={outProvider}
              onChange={(e) => setOutProvider(e.target.value)}
            >
              {PROVIDERS.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-[#566573]">
              Service sending outgoing calls or messages.
            </p>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Sender Number / ID *
            </label>
            <input
              className="input-field font-mono text-xs"
              placeholder="+91 98765 43210"
              value={outSender}
              onChange={(e) => setOutSender(e.target.value)}
            />
            <p className="mt-1 text-xs text-[#566573]">
              Number or brand name recipients see.
            </p>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Account ID / SID
            </label>
            <input
              className="input-field font-mono text-xs"
              placeholder="ACxxxxxxxx or Trunk ID"
              value={outAccountId}
              onChange={(e) => setOutAccountId(e.target.value)}
            />
            <p className="mt-1 text-xs text-[#566573]">
              Your account ID from the provider dashboard.
            </p>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              API Key / Auth Token
            </label>
            <div className="relative flex items-center">
              <input
                type={showOutKey ? "text" : "password"}
                className="input-field pr-9 font-mono text-xs"
                placeholder="••••••••"
                value={outApiKey}
                onChange={(e) => setOutApiKey(e.target.value)}
              />
              <button
                type="button"
                onClick={() => setShowOutKey((v) => !v)}
                className="absolute right-2.5 text-[#566573] hover:text-[#18222B]"
                aria-label="Toggle API key visibility"
              >
                {showOutKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              </button>
            </div>
            <p className="mt-1 text-xs text-[#566573]">
              Secret key used to send requests.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#DCE3E8] pt-3">
          <div className="text-xs">
            {outResult && (
              <span className={outResult.ok ? "text-[#0F6E6E]" : "text-[#A82A2A]"}>
                {outResult.message}
              </span>
            )}
          </div>
          <button type="submit" disabled={outSaving || loading} className="btn-primary">
            {outSaving ? "Testing…" : "Save & test connection"}
          </button>
        </div>
      </form>

      {/* Quick outbound dialer & reminders */}
      <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
        <form onSubmit={handleOutboundCall} className="sheet space-y-3 p-5">
          <h3 className="text-sm font-semibold text-[#18222B]">Place a call</h3>
          <input
            className="input-field font-mono text-xs"
            placeholder="9876543210 or +919876543210"
            value={toNumber}
            onChange={(e) => setToNumber(e.target.value)}
            required
          />
          <input
            className="input-field text-xs"
            placeholder="Reason (e.g. Appointment reminder)"
            value={purpose}
            onChange={(e) => setPurpose(e.target.value)}
          />
          <button type="submit" disabled={dialing} className="btn-primary w-full text-xs">
            {dialing ? "Calling…" : "Call number"}
          </button>
          {dialResult && (
            <p className={`text-xs ${dialResult.ok ? "text-[#0F6E6E]" : "text-[#A82A2A]"}`}>
              {dialResult.ok ? `Call started to ${dialResult.to}` : dialResult.error}
            </p>
          )}
        </form>

        <div className="sheet flex flex-col justify-between space-y-3 p-5">
          <div>
            <h3 className="text-sm font-semibold text-[#18222B]">Appointment reminders</h3>
            <p className="mt-1 text-xs leading-relaxed text-[#566573]">
              Send reminders for all upcoming scheduled visits.
              {sysStatus?.livekit_configured ? " LiveKit Cloud is connected." : ""}
            </p>
          </div>
          <button
            type="button"
            onClick={handleRunReminders}
            disabled={runningReminders}
            className="btn-secondary w-full text-xs"
          >
            {runningReminders ? "Running…" : "Run reminders now"}
          </button>
        </div>
      </div>

      {/* 3. Human Handoff / Warm Transfer */}
      <form onSubmit={handleTransfer} className="sheet space-y-4 p-5">
        <div className="border-b border-[#DCE3E8] pb-3">
          <h2 className="text-base font-semibold text-[#18222B]">
            Human handoff
          </h2>
          <p className="mt-0.5 text-xs text-[#566573]">
            Send a live call to your staff&apos;s phone number. If no call is active, a priority callback is saved on your Dashboard.
          </p>
        </div>

        <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="flex-1">
            <label className="mb-1 block text-xs font-medium text-[#18222B]">
              Staff phone number
            </label>
            <input
              className="input-field font-mono text-xs"
              placeholder="+91 98765 43210"
              value={transferTarget}
              onChange={(e) => setTransferTarget(e.target.value)}
              required
            />
          </div>
          <button type="submit" disabled={transferring} className="btn-primary shrink-0 text-xs">
            {transferring ? "Transferring…" : "Transfer to staff"}
          </button>
        </div>

        <div>
          <button
            type="button"
            onClick={() => setShowAdvancedTransfer((v) => !v)}
            className="text-xs font-medium text-[#566573] hover:text-[#0F6E6E]"
          >
            {showAdvancedTransfer ? "▾ Hide advanced (LiveKit SIP)" : "▸ Advanced (LiveKit SIP only)"}
          </button>
          {showAdvancedTransfer && (
            <div className="mt-3 grid grid-cols-1 gap-3 rounded border border-[#DCE3E8] bg-[#F8FAFB] p-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-medium text-[#18222B]">
                  LiveKit room name
                </label>
                <input
                  className="input-field font-mono text-xs"
                  placeholder="pipecat-..."
                  value={transferRoom}
                  onChange={(e) => setTransferRoom(e.target.value)}
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-[#18222B]">
                  Caller identity
                </label>
                <input
                  className="input-field font-mono text-xs"
                  placeholder="sip_9876543210"
                  value={transferIdentity}
                  onChange={(e) => setTransferIdentity(e.target.value)}
                />
              </div>
            </div>
          )}
        </div>

        {transferMsg && <p className="text-xs text-[#0F6E6E]">{transferMsg}</p>}
      </form>

      <OutboundCampaignsPanel agent={activeAgent} />

      <section className="rounded-lg border border-[#DCE3E8] bg-white p-5">
        <h2 className="mb-1 text-sm font-semibold text-[#18222B]">Number-to-Agent Routing</h2>
        <p className="mb-4 text-xs text-[#566573]">
          Map inbound Phone, SIP, or WhatsApp numbers to the active agent so calls route to the right business.
        </p>
        <ChannelNumbersPanel agent={activeAgent} />
      </section>
    </div>
  );
}
