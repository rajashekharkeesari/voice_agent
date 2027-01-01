"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Wrench,
  Plus,
  Trash2,
  Play,
  Power,
  CheckCircle2,
  XCircle,
  Sparkles,
  Server,
  Pencil,
  X,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

const HTTP_METHODS = ["POST", "GET", "PUT", "PATCH", "DELETE"];
const PARAM_TYPES = ["string", "number", "integer", "boolean"];

const METHOD_BADGE = {
  GET: "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]",
  POST: "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]",
  PUT: "border-[#E5C99A] bg-[#FDF6E9] text-[#A66300]",
  PATCH: "border-violet-500/30 bg-violet-500/10 text-violet-700",
  DELETE: "border-[#E6C5C5] bg-[#FDF5F5] text-[#A82A2A]",
};

const TOOL_PRESETS = [
  {
    label: "CRM Lead Webhook",
    name: "create_crm_lead",
    method: "POST",
    description: "Save a qualified caller lead into the external CRM.",
    url: "https://httpbin.org/post",
    parameters: [
      { name: "caller_name", type: "string", description: "Full name of caller", required: true },
      { name: "phone", type: "string", description: "Phone number", required: true },
      { name: "interest", type: "string", description: "Service or department requested", required: false },
    ],
  },
  {
    label: "Order / Report Status",
    name: "check_report_status",
    method: "GET",
    description: "Look up lab report or order status by ID.",
    url: "https://httpbin.org/get",
    parameters: [
      { name: "reference_id", type: "string", description: "Report or order reference ID", required: true },
    ],
  },
  {
    label: "WhatsApp Appointment Update",
    name: "send_whatsapp_appointment_update",
    method: "POST",
    description: "Send a WhatsApp message immediately after an appointment is scheduled, rescheduled, or cancelled.",
    url: "http://127.0.0.1:7860/api/whatsapp/send",
    parameters: [
      { name: "event", type: "string", description: "One of: scheduled, rescheduled, cancelled", required: true },
      { name: "phone_number", type: "string", description: "Patient 10-digit WhatsApp mobile number", required: true },
      { name: "patient_name", type: "string", description: "Patient full name", required: true },
      { name: "doctor_name", type: "string", description: "Doctor full name with Dr.", required: false },
      { name: "appointment_date", type: "string", description: "Readable date and time", required: false },
    ],
  },
];

function emptyParam() {
  return { name: "", type: "string", description: "", required: true };
}

export default function CustomToolsPanel({ agent }) {
  const { toast } = useToast();
  const [mcpInfo, setMcpInfo] = useState({ connected: false, server_url: "", tools: [], loading: true });
  const [tools, setTools] = useState([]);
  const [loading, setLoading] = useState(false);

  // Builder state
  const [editingToolId, setEditingToolId] = useState(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [method, setMethod] = useState("POST");
  const [url, setUrl] = useState("");
  const [headersRaw, setHeadersRaw] = useState("{}");
  const [timeoutSeconds, setTimeoutSeconds] = useState(10);
  const [params, setParams] = useState([emptyParam()]);
  const [saving, setSaving] = useState(false);

  // Test runner state: toolId -> { argsText, running, result }
  const [testState, setTestState] = useState({});

  const loadTools = useCallback(async () => {
    if (!agent?.id) {
      setTools([]);
      return;
    }
    setLoading(true);
    try {
      const data = await apiFetch(`/api/agents/${agent.id}/tools`);
      setTools(data);
    } catch {
      setTools([]);
    } finally {
      setLoading(false);
    }
  }, [agent?.id]);

  useEffect(() => {
    loadTools();
  }, [loadTools]);

  useEffect(() => {
    const query = agent?.id ? `?agent_id=${agent.id}` : "";
    apiFetch(`/api/mcp/tools${query}`)
      .then((data) => setMcpInfo({ ...data, loading: false }))
      .catch(() => setMcpInfo({ connected: false, server_url: "", tools: [], loading: false }));
  }, [agent?.id, agent?.use_builtin_db]);

  const applyPreset = (preset) => {
    setName(preset.name);
    setMethod(preset.method);
    setDescription(preset.description);
    setUrl(preset.url);
    setParams(preset.parameters.map((p) => ({ ...p })));
  };

  const updateParam = (idx, key, val) => {
    setParams((prev) => prev.map((p, i) => (i === idx ? { ...p, [key]: val } : p)));
  };

  const resetForm = () => {
    setEditingToolId(null);
    setName("");
    setDescription("");
    setMethod("POST");
    setUrl("");
    setHeadersRaw("{}");
    setTimeoutSeconds(10);
    setParams([emptyParam()]);
  };

  const startEditTool = (tool) => {
    setEditingToolId(tool.id);
    setName(tool.name || "");
    setDescription(tool.description || "");
    setMethod(tool.method || "POST");
    setUrl(tool.url || "");
    setHeadersRaw(JSON.stringify(tool.headers || {}, null, 2));
    setTimeoutSeconds(tool.timeout_seconds || 10);
    setParams(
      tool.parameters?.length
        ? tool.parameters.map((p) => ({ ...p }))
        : [emptyParam()],
    );
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!agent?.id) return;

    let parsedHeaders = {};
    try {
      parsedHeaders = headersRaw.trim() ? JSON.parse(headersRaw) : {};
      if (typeof parsedHeaders !== "object" || Array.isArray(parsedHeaders)) {
        throw new Error("Headers must be a JSON object.");
      }
    } catch (err) {
      toast(`Invalid headers JSON: ${err.message}`, "error");
      return;
    }

    setSaving(true);
    try {
      const cleanParams = params.filter((p) => p.name.trim());
      if (editingToolId) {
        await apiFetch(`/api/tools/${editingToolId}`, {
          method: "PATCH",
          body: JSON.stringify({
            name,
            description,
            method,
            url,
            headers: parsedHeaders,
            parameters: cleanParams,
            timeout_seconds: Number(timeoutSeconds) || 10,
          }),
        });
        toast(`Updated tool "${name}".`, "success");
      } else {
        await apiFetch(`/api/agents/${agent.id}/tools`, {
          method: "POST",
          body: JSON.stringify({
            name,
            description,
            method,
            url,
            headers: parsedHeaders,
            parameters: cleanParams,
            timeout_seconds: Number(timeoutSeconds) || 10,
            enabled: true,
          }),
        });
        toast("Custom tool added! The agent can use it immediately.", "success");
      }
      resetForm();
      await loadTools();
    } catch (err) {
      toast(`Could not save tool: ${err.message}`, "error");
    } finally {
      setSaving(false);
    }
  };

  const handleToggleEnabled = async (tool) => {
    try {
      await apiFetch(`/api/tools/${tool.id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !tool.enabled }),
      });
      toast(`${tool.name} ${tool.enabled ? "disabled" : "enabled"}.`, "success");
      await loadTools();
    } catch (err) {
      toast(`Could not update tool: ${err.message}`, "error");
    }
  };

  const handleDelete = async (tool) => {
    try {
      await apiFetch(`/api/tools/${tool.id}`, { method: "DELETE" });
      toast(`${tool.name} deleted.`, "success");
      await loadTools();
    } catch (err) {
      toast(`Could not delete tool: ${err.message}`, "error");
    }
  };

  const buildSampleArgs = (tool) => {
    const sample = {};
    for (const p of tool.parameters || []) {
      sample[p.name] =
        p.type === "boolean" ? true : p.type === "integer" ? 1 : p.type === "number" ? 1.5 : "test";
    }
    return JSON.stringify(sample, null, 2);
  };

  const openTester = (tool) => {
    setTestState((prev) => {
      if (prev[tool.id]?.open) {
        return { ...prev, [tool.id]: { ...prev[tool.id], open: false } };
      }
      return {
        ...prev,
        [tool.id]: {
          open: true,
          argsText: prev[tool.id]?.argsText ?? buildSampleArgs(tool),
          running: false,
          result: null,
        },
      };
    });
  };

  const runTest = async (tool) => {
    const current = testState[tool.id] || {};
    let parsedArgs = {};
    try {
      parsedArgs = current.argsText?.trim() ? JSON.parse(current.argsText) : {};
    } catch (err) {
      toast(`Invalid test JSON: ${err.message}`, "error");
      return;
    }

    setTestState((prev) => ({
      ...prev,
      [tool.id]: { ...prev[tool.id], running: true, result: null },
    }));
    try {
      const result = await apiFetch(`/api/tools/${tool.id}/test`, {
        method: "POST",
        body: JSON.stringify({ arguments: parsedArgs }),
      });
      setTestState((prev) => ({
        ...prev,
        [tool.id]: { ...prev[tool.id], running: false, result },
      }));
    } catch (err) {
      setTestState((prev) => ({
        ...prev,
        [tool.id]: {
          ...prev[tool.id],
          running: false,
          result: { success: false, error: err.message },
        },
      }));
    }
  };

  if (!agent) {
    return (
      <p className="py-8 text-center text-sm text-[#566573]">
        Select or create an agent to attach custom HTTP/webhook tools.
      </p>
    );
  }

  return (
    <div className="space-y-6">
      {/* Built-in MCP Server Tools (automatically attached to every agent) */}
      <div className="space-y-3 rounded-xl border border-[#B8DADA] bg-[#EBF4F4] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Server className="h-4 w-4 text-[#0F6E6E]" />
            <span className="text-sm font-semibold text-[#18222B]">Built-in MCP Tools</span>
            <span className="rounded-full bg-[#EDF1F4] px-2 py-0.5 font-mono text-[10px] text-[#18222B]">
              {mcpInfo.tools?.length || 0} connected
            </span>
          </div>
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[10px] font-medium ${
              mcpInfo.connected
                ? "bg-[#EBF4F4] text-[#0F6E6E]"
                : mcpInfo.loading
                  ? "bg-[#FDF6E9] text-[#A66300]"
                  : "bg-[#FDF5F5] text-[#A82A2A]"
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                mcpInfo.connected ? "bg-emerald-400" : mcpInfo.loading ? "bg-amber-400 animate-pulse" : "bg-rose-400"
              }`}
            />
            {mcpInfo.connected ? "MCP Live" : mcpInfo.loading ? "Checking…" : "MCP Offline"}
          </span>
        </div>
        {mcpInfo.server_url && (
          <div className="font-mono text-[11px] text-[#566573]">{mcpInfo.server_url}</div>
        )}
        {mcpInfo.tools?.length > 0 && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {mcpInfo.tools.map((t) => (
              <div
                key={t.name}
                className="rounded-lg border border-[#DCE3E8] bg-[#EDF1F4] px-3 py-2"
              >
                <div className="font-mono text-xs font-semibold text-[#0F6E6E]">{t.name}</div>
                {t.description && (
                  <p className="mt-0.5 line-clamp-2 text-[11px] text-[#566573]">{t.description}</p>
                )}
                {t.parameters?.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {t.parameters.map((p) => (
                      <span
                        key={p.name}
                        className="rounded bg-[#EDF1F4] px-1.5 py-0.5 font-mono text-[10px] text-[#566573]"
                      >
                        {p.name}
                        {p.required ? "*" : ""}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Divider for Custom HTTP/Webhook Tools */}
      <div className="flex items-center justify-between pt-1">
        <div className="flex items-center gap-2 text-sm font-semibold text-[#18222B]">
          <Wrench className="h-4 w-4 text-[#0F6E6E]" />
          Custom HTTP / Webhook Tools
        </div>
        <span className="rounded-full bg-[#EDF1F4] px-2 py-0.5 font-mono text-[10px] text-[#18222B]">
          {tools.length} custom
        </span>
      </div>

      {/* Quick Presets */}
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex items-center gap-1 text-[11px] font-medium uppercase tracking-wider text-[#566573]">
          <Sparkles className="h-3 w-3 text-[#0F6E6E]" /> Presets:
        </span>
        {TOOL_PRESETS.map((preset) => (
          <button
            key={preset.name}
            type="button"
            onClick={() => applyPreset(preset)}
            className="rounded-full border border-[#DCE3E8] bg-[#F6F8F9] px-3 py-1 text-xs text-[#18222B] transition hover:border-[#B8DADA] hover:text-emerald-800"
          >
            {preset.label}
          </button>
        ))}
      </div>

      {/* Add Custom Tool Form */}
      <form
        onSubmit={handleCreate}
        className="space-y-3.5 rounded-xl border border-[#DCE3E8] bg-[#F6F8F9] p-4"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
          <div className="sm:col-span-2">
            <label className="mb-1 block text-[11px] font-medium text-[#566573]">
              Tool Name (snake_case)
            </label>
            <input
              className="input-field font-mono text-xs"
              placeholder="e.g. create_crm_lead"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium text-[#566573]">Method</label>
            <select
              className="input-field font-mono text-xs"
              value={method}
              onChange={(e) => setMethod(e.target.value)}
            >
              {HTTP_METHODS.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium text-[#566573]">
              Timeout (s)
            </label>
            <input
              type="number"
              min={2}
              max={30}
              className="input-field font-mono text-xs"
              value={timeoutSeconds}
              onChange={(e) => setTimeoutSeconds(e.target.value)}
            />
          </div>
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-[#566573]">
            Endpoint URL (HTTP / HTTPS)
          </label>
          <input
            type="url"
            className="input-field font-mono text-xs"
            placeholder="https://api.example.com/v1/leads"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            required
          />
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-[#566573]">
            Description (tells the AI when to call this tool)
          </label>
          <textarea
            rows={2}
            className="input-field text-xs"
            placeholder="Call this tool when the caller asks to check their lab report status…"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            required
          />
        </div>

        {/* Dynamic Parameters Builder */}
        <div className="space-y-2 rounded-lg border border-[#DCE3E8] bg-[#F6F8F9] p-3">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-[#566573]">
              Parameters
            </span>
            <button
              type="button"
              onClick={() => setParams((prev) => [...prev, emptyParam()])}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-[#0F6E6E] hover:text-[#0F6E6E]"
            >
              <Plus className="h-3 w-3" /> Add parameter
            </button>
          </div>
          {params.map((p, idx) => (
            <div key={idx} className="grid grid-cols-1 gap-2 sm:grid-cols-12 sm:items-center">
              <input
                className="input-field font-mono text-xs sm:col-span-3"
                placeholder="param_name"
                value={p.name}
                onChange={(e) => updateParam(idx, "name", e.target.value)}
              />
              <select
                className="input-field font-mono text-xs sm:col-span-2"
                value={p.type}
                onChange={(e) => updateParam(idx, "type", e.target.value)}
              >
                {PARAM_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
              <input
                className="input-field text-xs sm:col-span-4"
                placeholder="Description for AI"
                value={p.description}
                onChange={(e) => updateParam(idx, "description", e.target.value)}
              />
              <label className="flex items-center gap-1.5 text-[11px] text-[#18222B] sm:col-span-2">
                <input
                  type="checkbox"
                  checked={p.required}
                  onChange={(e) => updateParam(idx, "required", e.target.checked)}
                  className="accent-emerald-500"
                />
                Required
              </label>
              <button
                type="button"
                onClick={() => setParams((prev) => prev.filter((_, i) => i !== idx))}
                className="justify-self-end rounded p-1 text-[#566573] hover:bg-[#FDF5F5] hover:text-[#A82A2A] sm:col-span-1"
                title="Remove parameter"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-[#566573]">
            Headers JSON (optional — e.g. API keys / Bearer token)
          </label>
          <input
            className="input-field font-mono text-xs"
            placeholder='{"Authorization": "Bearer ..."}'
            value={headersRaw}
            onChange={(e) => setHeadersRaw(e.target.value)}
          />
        </div>

        <div className="flex items-center justify-end gap-2">
          {editingToolId && (
            <button type="button" onClick={resetForm} className="btn-secondary">
              <X className="h-4 w-4" />
              Cancel edit
            </button>
          )}
          <button type="submit" disabled={saving} className="btn-primary">
            <Wrench className="h-4 w-4" />
            {saving ? "Saving…" : editingToolId ? "Update tool" : "Save custom tool"}
          </button>
        </div>
      </form>

      {/* Configured Tools List */}
      {loading ? (
        <p className="py-4 text-center text-sm text-[#566573]">Loading tools…</p>
      ) : !tools.length ? (
        <p className="py-6 text-center text-sm text-[#566573]">
          No custom tools attached yet. Add a webhook above or pick a preset to get started.
        </p>
      ) : (
        <div className="space-y-3">
          {tools.map((tool) => {
            const ts = testState[tool.id];
            return (
              <div
                key={tool.id}
                className={`rounded-xl border p-4 transition ${
                  tool.enabled
                    ? "border-[#DCE3E8] bg-[#F6F8F9]"
                    : "border-[#DCE3E8] bg-white/[0.01] opacity-60"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                          METHOD_BADGE[tool.method] || METHOD_BADGE.POST
                        }`}
                      >
                        {tool.method}
                      </span>
                      <span className="font-mono text-sm font-semibold text-[#18222B]">
                        {tool.name}
                      </span>
                      {!tool.enabled && (
                        <span className="rounded-full bg-[#F6F8F9]0/20 px-2 py-0.5 text-[10px] text-[#566573]">
                          Disabled
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-xs text-[#566573]">{tool.description}</p>
                    <div className="mt-1.5 truncate font-mono text-[11px] text-[#566573]">
                      {tool.url}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => startEditTool(tool)}
                      className="rounded-lg p-1.5 text-[#566573] transition hover:bg-[#F6F8F9] hover:text-[#0F6E6E]"
                      title="Edit tool"
                    >
                      <Pencil className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      onClick={() => openTester(tool)}
                      className="btn-secondary !px-2.5 !py-1.5 !text-xs"
                    >
                      <Play className="h-3.5 w-3.5 text-[#0F6E6E]" />
                      Test
                    </button>
                    <button
                      type="button"
                      onClick={() => handleToggleEnabled(tool)}
                      className="btn-secondary !px-2.5 !py-1.5 !text-xs"
                      title={tool.enabled ? "Disable tool" : "Enable tool"}
                    >
                      <Power
                        className={`h-3.5 w-3.5 ${
                          tool.enabled ? "text-[#0F6E6E]" : "text-[#566573]"
                        }`}
                      />
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDelete(tool)}
                      className="rounded-lg p-1.5 text-[#566573] transition hover:bg-[#FDF5F5] hover:text-[#A82A2A]"
                      title="Delete tool"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </div>

                {tool.parameters?.length > 0 && (
                  <div className="mt-2.5 flex flex-wrap gap-1.5">
                    {tool.parameters.map((p) => (
                      <span
                        key={p.name}
                        className="rounded-md border border-[#DCE3E8] bg-[#F6F8F9] px-2 py-0.5 font-mono text-[10px] text-[#18222B]"
                      >
                        {p.name}: {p.type}
                        {p.required ? "*" : ""}
                      </span>
                    ))}
                  </div>
                )}

                {ts?.open && (
                  <div className="mt-3.5 space-y-2.5 rounded-lg border border-[#DCE3E8] bg-[#F6F8F9] p-3">
                    <div className="flex items-center justify-between text-[11px] font-medium text-[#566573]">
                      <span>Test Arguments (JSON)</span>
                      <button
                        type="button"
                        disabled={ts.running}
                        onClick={() => runTest(tool)}
                        className="btn-primary !px-3 !py-1 !text-xs"
                      >
                        <Play className="h-3 w-3" />
                        {ts.running ? "Running…" : "Send Request"}
                      </button>
                    </div>
                    <textarea
                      rows={4}
                      className="input-field font-mono text-xs"
                      value={ts.argsText}
                      onChange={(e) =>
                        setTestState((prev) => ({
                          ...prev,
                          [tool.id]: { ...prev[tool.id], argsText: e.target.value },
                        }))
                      }
                    />
                    {ts.result && (
                      <div className="space-y-1.5">
                        <div className="flex items-center gap-2 text-xs">
                          {ts.result.success ? (
                            <span className="inline-flex items-center gap-1 font-medium text-[#0F6E6E]">
                              <CheckCircle2 className="h-3.5 w-3.5" /> HTTP{" "}
                              {ts.result.status_code}
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 font-medium text-rose-400">
                              <XCircle className="h-3.5 w-3.5" /> Failed
                              {ts.result.status_code ? ` (HTTP ${ts.result.status_code})` : ""}
                            </span>
                          )}
                          {ts.result.latency_ms != null && (
                            <span className="font-mono text-[#566573]">
                              {ts.result.latency_ms} ms
                            </span>
                          )}
                        </div>
                        <pre className="max-h-40 overflow-auto rounded-lg bg-[#EDF1F4] p-2.5 font-mono text-[11px] text-[#18222B]">
                          {JSON.stringify(ts.result.response ?? ts.result.error, null, 2)}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
