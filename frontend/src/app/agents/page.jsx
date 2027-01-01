"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import { Pencil, Trash2, Check, X, Plus, PhoneCall, Volume2 } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

const CustomToolsPanel = dynamic(() => import("@/components/CustomToolsPanel"), {
  ssr: false,
  loading: () => (
    <p className="py-8 text-center text-xs text-[#566573]">Loading tools…</p>
  ),
});
const PersonaPanel = dynamic(() => import("@/components/PersonaPanel"), {
  ssr: false,
  loading: () => (
    <p className="py-8 text-center text-xs text-[#566573]">Loading persona…</p>
  ),
});
const BusinessDataPanel = dynamic(() => import("@/components/BusinessDataPanel"), {
  ssr: false,
  loading: () => (
    <p className="py-8 text-center text-xs text-[#566573]">Loading business data…</p>
  ),
});
const ChannelNumbersPanel = dynamic(() => import("@/components/ChannelNumbersPanel"), {
  ssr: false,
  loading: () => (
    <p className="py-8 text-center text-xs text-[#566573]">Loading channels…</p>
  ),
});

const BUSINESS_TYPES = [
  "hospital",
  "clinic",
  "dental",
  "diagnostic_lab",
  "salon",
  "real_estate",
  "customer_support",
  "service_desk",
];
const KB_CATEGORIES = ["faq", "pricing", "insurance", "directions", "prep", "policy"];

export default function AgentsPage() {
  const { toast } = useToast();
  const [agents, setAgents] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [entries, setEntries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [rightTab, setRightTab] = useState("kb"); // "kb" | "tools"

  // Create / Edit agent form
  const [editingAgentId, setEditingAgentId] = useState(null);
  const [businessName, setBusinessName] = useState("");
  const [agentName, setAgentName] = useState("");
  const [businessType, setBusinessType] = useState("hospital");
  const [greetingText, setGreetingText] = useState("");
  const [instructions, setInstructions] = useState("");
  const [voice, setVoice] = useState("Avinash");
  const [useBuiltinDb, setUseBuiltinDb] = useState(true);
  const [voices, setVoices] = useState(["Avinash"]);
  const [previewing, setPreviewing] = useState(false);
  const [savingAgent, setSavingAgent] = useState(false);

  // Add KB form
  const [kbTitle, setKbTitle] = useState("");
  const [kbCategory, setKbCategory] = useState("faq");
  const [kbContent, setKbContent] = useState("");
  const [savingKb, setSavingKb] = useState(false);

  // Inline Edit KB state
  const [editingKbId, setEditingKbId] = useState(null);
  const [editKbTitle, setEditKbTitle] = useState("");
  const [editKbCategory, setEditKbCategory] = useState("faq");
  const [editKbContent, setEditKbContent] = useState("");

  const loadAgents = useCallback(async () => {
    setLoading(true);
    try {
      const list = await apiFetch("/api/agents");
      setAgents(list);
      const active = list.find((a) => a.is_active) || list[0] || null;
      setSelectedId((prev) =>
        prev && list.some((a) => a.id === prev) ? prev : active ? active.id : null,
      );
    } catch (err) {
      toast(`Could not load agents: ${err.message}`, "error");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  const loadKnowledge = useCallback(async (agentId) => {
    if (!agentId) {
      setEntries([]);
      return;
    }
    try {
      const data = await apiFetch(`/api/agents/${agentId}/knowledge`);
      setEntries(data);
    } catch {
      setEntries([]);
    }
  }, []);

  useEffect(() => {
    loadAgents();
    apiFetch("/api/voices")
      .then((d) => {
        if (Array.isArray(d?.voices) && d.voices.length) setVoices(d.voices);
      })
      .catch(() => {});
  }, [loadAgents]);

  useEffect(() => {
    loadKnowledge(selectedId);
    setEditingKbId(null);
  }, [selectedId, loadKnowledge]);

  const resetAgentForm = () => {
    setEditingAgentId(null);
    setBusinessName("");
    setAgentName("");
    setBusinessType("hospital");
    setGreetingText("");
    setInstructions("");
    setVoice("Avinash");
    setUseBuiltinDb(true);
  };

  const startEditAgent = (agent) => {
    setEditingAgentId(agent.id);
    setBusinessName(agent.business_name || "");
    setAgentName(agent.agent_name || "");
    setBusinessType(agent.business_type || "hospital");
    setGreetingText(agent.greeting_text || "");
    setInstructions(agent.custom_instructions || "");
    setVoice(agent.voice || "Avinash");
    setUseBuiltinDb(agent.use_builtin_db !== false);
  };

  const handlePreviewVoice = async () => {
    setPreviewing(true);
    try {
      const token = localStorage.getItem("carevoice-auth-token") || "";
      const res = await fetch("/api/voices/preview", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          voice,
          text:
            greetingText.trim() ||
            `Hello! Thank you for calling ${businessName || "our clinic"}. I'm ${agentName || "your receptionist"}. How can I help you today?`,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.onended = () => URL.revokeObjectURL(url);
      await audio.play();
    } catch (err) {
      toast(`Could not preview voice: ${err.message}`, "error");
    } finally {
      setPreviewing(false);
    }
  };

  const handleSaveAgent = async (e) => {
    e.preventDefault();
    setSavingAgent(true);
    try {
      if (editingAgentId) {
        const previous = agents.find((a) => a.id === editingAgentId);
        let nextGreeting = greetingText;
        let nextInstructions = instructions;
        if (previous?.agent_name && agentName.trim() && previous.agent_name.toLowerCase() !== agentName.trim().toLowerCase()) {
          const escaped = previous.agent_name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
          const re = new RegExp(`\\b${escaped}\\b`, "gi");
          nextGreeting = nextGreeting.replace(re, agentName.trim());
          nextInstructions = nextInstructions.replace(re, agentName.trim());
        }
        const updated = await apiFetch(`/api/agents/${editingAgentId}`, {
          method: "PATCH",
          body: JSON.stringify({
            business_name: businessName,
            agent_name: agentName,
            business_type: businessType,
            greeting_text: nextGreeting,
            custom_instructions: nextInstructions,
            voice,
            use_builtin_db: useBuiltinDb,
          }),
        });
        toast(`Saved changes to ${updated.agent_name}.`, "success");
        resetAgentForm();
        await loadAgents();
      } else {
        const created = await apiFetch("/api/agents", {
          method: "POST",
          body: JSON.stringify({
            business_name: businessName,
            agent_name: agentName,
            business_type: businessType,
            greeting_text: greetingText,
            custom_instructions: instructions,
            voice,
            use_builtin_db: useBuiltinDb,
            activate: true,
          }),
        });
        resetAgentForm();
        setSelectedId(created.id);
        toast(`Agent "${created.agent_name}" created and activated.`, "success");
        await loadAgents();
      }
    } catch (err) {
      toast(`Could not save agent: ${err.message}`, "error");
    } finally {
      setSavingAgent(false);
    }
  };

  const handleActivate = async (agent) => {
    try {
      await apiFetch(`/api/agents/${agent.id}/activate`, { method: "POST" });
      setSelectedId(agent.id);
      toast(`${agent.agent_name} is now active.`, "success");
      await loadAgents();
    } catch (err) {
      toast(`Could not activate agent: ${err.message}`, "error");
    }
  };

  const handleAddKb = async (e) => {
    e.preventDefault();
    if (!selectedId) return;
    setSavingKb(true);
    try {
      await apiFetch(`/api/agents/${selectedId}/knowledge`, {
        method: "POST",
        body: JSON.stringify({
          title: kbTitle,
          category: kbCategory,
          content: kbContent,
        }),
      });
      setKbTitle("");
      setKbContent("");
      toast("Knowledge entry added.", "success");
      await loadKnowledge(selectedId);
    } catch (err) {
      toast(`Could not save entry: ${err.message}`, "error");
    } finally {
      setSavingKb(false);
    }
  };

  const startEditKb = (entry) => {
    setEditingKbId(entry.id);
    setEditKbTitle(entry.title);
    setEditKbCategory(entry.category || "faq");
    setEditKbContent(entry.content);
  };

  const handleSaveKbEdit = async (e, id) => {
    e.preventDefault();
    try {
      await apiFetch(`/api/knowledge/${id}`, {
        method: "PATCH",
        body: JSON.stringify({
          title: editKbTitle,
          category: editKbCategory,
          content: editKbContent,
        }),
      });
      setEditingKbId(null);
      toast("Knowledge entry updated.", "success");
      await loadKnowledge(selectedId);
    } catch (err) {
      toast(`Could not update entry: ${err.message}`, "error");
    }
  };

  const handleDeleteKb = async (id) => {
    try {
      await apiFetch(`/api/knowledge/${id}`, { method: "DELETE" });
      toast("Knowledge entry deleted.", "success");
      await loadKnowledge(selectedId);
    } catch (err) {
      toast(`Could not delete entry: ${err.message}`, "error");
    }
  };

  const selectedAgent = agents.find((a) => a.id === selectedId) || null;

  return (
    <div className="mx-auto flex max-w-[1440px] flex-col space-y-4 p-4 sm:p-6 lg:h-full lg:overflow-hidden">
      <div className="flex shrink-0 flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#18222B]">
            Agents &amp; knowledge base
          </h1>
          <p className="mt-1 text-sm text-[#566573]">
            Edit your receptionist&apos;s name, greeting, prompt instructions, knowledge facts, and tools.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link href="/call" className="btn-secondary">
            <PhoneCall className="h-4 w-4" />
            Test call
          </Link>
          <Link href="/onboarding" className="btn-primary">
            <Plus className="h-4 w-4" />
            New agent wizard
          </Link>
        </div>
      </div>

      <div className="sheet grid grid-cols-1 divide-y divide-[#DCE3E8] lg:min-h-0 lg:flex-1 lg:grid-cols-12 lg:divide-x lg:divide-y-0 lg:overflow-hidden">
        {/* Left column: Agent list + Create/Edit form (independent scroll) */}
        <section className="flex flex-col space-y-5 p-5 lg:col-span-5 lg:min-h-0 lg:overflow-y-auto">
          {/* Configured Agents */}
          <div>
            <div className="mb-2.5 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#18222B]">
                Configured agents ({agents.length})
              </h2>
              {editingAgentId && (
                <button
                  type="button"
                  onClick={resetAgentForm}
                  className="text-xs font-medium text-[#566573] hover:text-[#18222B]"
                >
                  + Create new instead
                </button>
              )}
            </div>

            {loading ? (
              <p className="py-3 text-xs text-[#566573]">Loading agents…</p>
            ) : !agents.length ? (
              <p className="py-3 text-xs text-[#566573]">No agents yet.</p>
            ) : (
              <div className="divide-y divide-[#EDF1F4] rounded border border-[#DCE3E8]">
                {agents.map((agent) => {
                  const isSelected = agent.id === selectedId;
                  return (
                    <div
                      key={agent.id}
                      onClick={() => setSelectedId(agent.id)}
                      className={`flex cursor-pointer items-center justify-between gap-2 border-l-[3px] px-3.5 py-3 transition-colors ${
                        isSelected
                          ? "border-[#0F6E6E] bg-[#EBF4F4]"
                          : "border-transparent hover:bg-[#F6F8F9]"
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="truncate text-sm font-medium text-[#18222B]">
                            {agent.agent_name}
                          </span>
                          {agent.is_active && (
                            <span className="rounded border border-[#B8DADA] bg-white px-1.5 py-0.5 text-[10px] font-medium text-[#0F6E6E]">
                              Active
                            </span>
                          )}
                        </div>
                        <div className="truncate text-xs text-[#566573]">
                          {agent.business_name} · {agent.business_type} · {agent.voice || "Avinash"}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedId(agent.id);
                            startEditAgent(agent);
                          }}
                          className="rounded p-1.5 text-[#566573] hover:bg-white hover:text-[#0F6E6E]"
                          title="Edit agent name, greeting & prompt"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        {!agent.is_active && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              handleActivate(agent);
                            }}
                            className="btn-secondary px-2 py-1 text-xs"
                          >
                            Activate
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Create / Edit Agent Form */}
          <form onSubmit={handleSaveAgent} className="space-y-3 border-t border-[#DCE3E8] pt-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#18222B]">
                {editingAgentId ? `Edit ${agentName || "agent"}` : "Create new agent"}
              </h2>
              {editingAgentId && (
                <button
                  type="button"
                  onClick={resetAgentForm}
                  className="inline-flex items-center gap-1 text-xs text-[#566573] hover:text-[#A82A2A]"
                >
                  <X className="h-3.5 w-3.5" /> Cancel
                </button>
              )}
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Business name
              </label>
              <input
                className="input-field"
                placeholder="Your business name"
                value={businessName}
                onChange={(e) => setBusinessName(e.target.value)}
                required
              />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-medium text-[#18222B]">
                  Agent name
                </label>
                <input
                  className="input-field"
                  placeholder="e.g. Riya, Priya, Aarav"
                  value={agentName}
                  onChange={(e) => setAgentName(e.target.value)}
                  required
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-[#18222B]">
                  Type
                </label>
                <select
                  className="input-field capitalize"
                  value={businessType}
                  onChange={(e) => setBusinessType(e.target.value)}
                >
                  {BUSINESS_TYPES.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Voice
              </label>
              <div className="flex gap-2">
                <select
                  className="input-field flex-1"
                  value={voice}
                  onChange={(e) => setVoice(e.target.value)}
                >
                  {voices.map((v) => (
                    <option key={v} value={v}>
                      {v}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={handlePreviewVoice}
                  disabled={previewing}
                  className="btn-secondary shrink-0 px-3 text-xs"
                  title="Play voice preview"
                >
                  <Volume2 className="h-3.5 w-3.5" />
                  {previewing ? "Playing…" : "Preview"}
                </button>
              </div>
              <p className="mt-1 text-xs text-[#566573]">
                Applies to both the greeting and live call replies.
              </p>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Greeting
              </label>
              <input
                className="input-field"
                placeholder="Hello! Thank you for calling…"
                value={greetingText}
                onChange={(e) => setGreetingText(e.target.value)}
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-[#18222B]">
                Prompt / custom instructions
              </label>
              <textarea
                rows={4}
                className="input-field leading-relaxed"
                placeholder="Always ask for insurance ID before confirming…"
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
              />
              <p className="mt-1 text-xs text-[#566573]">
                Core voice, booking, language, and safety rules are always applied alongside these instructions.
              </p>
            </div>

            <label className="flex items-start gap-2.5 rounded-lg border border-[#DCE3E8] bg-[#F7FAFA] p-3 cursor-pointer">
              <input
                type="checkbox"
                className="mt-0.5 h-4 w-4 accent-[#0F6E6E]"
                checked={useBuiltinDb}
                onChange={(e) => setUseBuiltinDb(e.target.checked)}
              />
              <span className="text-xs leading-snug text-[#18222B]">
                <span className="font-medium block">Use built-in database tools</span>
                <span className="text-[#566573]">
                  On (default): uses our built-in DB tools plus any custom CRM/API tools you add. Turn off to use only your own custom CRM/API tools.
                </span>
              </span>
            </label>

            <button type="submit" disabled={savingAgent} className="btn-primary w-full">
              {savingAgent
                ? "Saving…"
                : editingAgentId
                  ? "Save changes"
                  : "Create & activate agent"}
            </button>
          </form>
        </section>

        {/* Right column: Knowledge Base & Custom Tools (independent scroll) */}
        <section className="flex flex-col p-4 sm:p-5 lg:col-span-7 lg:min-h-0 lg:overflow-y-auto">
          <div className="mb-4 shrink-0 border-b border-[#DCE3E8]">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex min-w-0 gap-4 overflow-x-auto">
                <button
                  type="button"
                  onClick={() => setRightTab("kb")}
                  className={`shrink-0 whitespace-nowrap border-b-2 pb-2.5 text-sm font-medium transition-colors ${
                    rightTab === "kb"
                      ? "border-[#0F6E6E] text-[#0F6E6E]"
                      : "border-transparent text-[#566573] hover:text-[#18222B]"
                  }`}
                >
                  Knowledge ({entries.length})
                </button>
                <button
                  type="button"
                  onClick={() => setRightTab("tools")}
                  className={`shrink-0 whitespace-nowrap border-b-2 pb-2.5 text-sm font-medium transition-colors ${
                    rightTab === "tools"
                      ? "border-[#0F6E6E] text-[#0F6E6E]"
                      : "border-transparent text-[#566573] hover:text-[#18222B]"
                  }`}
                >
                  Tools
                </button>
                <button
                  type="button"
                  onClick={() => setRightTab("persona")}
                  className={`shrink-0 whitespace-nowrap border-b-2 pb-2.5 text-sm font-medium transition-colors ${
                    rightTab === "persona"
                      ? "border-[#0F6E6E] text-[#0F6E6E]"
                      : "border-transparent text-[#566573] hover:text-[#18222B]"
                  }`}
                >
                  Persona
                </button>
                <button
                  type="button"
                  onClick={() => setRightTab("data")}
                  className={`shrink-0 whitespace-nowrap border-b-2 pb-2.5 text-sm font-medium transition-colors ${
                    rightTab === "data"
                      ? "border-[#0F6E6E] text-[#0F6E6E]"
                      : "border-transparent text-[#566573] hover:text-[#18222B]"
                  }`}
                >
                  Data
                </button>
                <button
                  type="button"
                  onClick={() => setRightTab("channels")}
                  className={`shrink-0 whitespace-nowrap border-b-2 pb-2.5 text-sm font-medium transition-colors ${
                    rightTab === "channels"
                      ? "border-[#0F6E6E] text-[#0F6E6E]"
                      : "border-transparent text-[#566573] hover:text-[#18222B]"
                  }`}
                >
                  Channels
                </button>
              </div>
              <span className="truncate pb-2 text-xs text-[#566573] sm:shrink-0">
                {selectedAgent
                  ? `${selectedAgent.agent_name} · ${selectedAgent.business_name}`
                  : "No agent selected"}
              </span>
            </div>
          </div>

          {rightTab === "tools" ? (
            <CustomToolsPanel agent={selectedAgent} />
          ) : rightTab === "persona" ? (
            <PersonaPanel agent={selectedAgent} onSaved={loadAgents} />
          ) : rightTab === "data" ? (
            <BusinessDataPanel agent={selectedAgent} />
          ) : rightTab === "channels" ? (
            <ChannelNumbersPanel agent={selectedAgent} />
          ) : (
            <div className="space-y-4">
              {selectedAgent && (
                <form
                  onSubmit={handleAddKb}
                  className="space-y-3 rounded border border-[#DCE3E8] bg-[#F6F8F9] p-4"
                >
                  <div className="text-xs font-medium text-[#18222B]">
                    Add knowledge entry
                  </div>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                    <input
                      className="input-field sm:col-span-2"
                      placeholder="Title (e.g. Visiting hours)"
                      value={kbTitle}
                      onChange={(e) => setKbTitle(e.target.value)}
                      required
                    />
                    <select
                      className="input-field capitalize"
                      value={kbCategory}
                      onChange={(e) => setKbCategory(e.target.value)}
                    >
                      {KB_CATEGORIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                  <textarea
                    rows={2}
                    className="input-field"
                    placeholder="Exact fact the receptionist should share…"
                    value={kbContent}
                    onChange={(e) => setKbContent(e.target.value)}
                    required
                  />
                  <div className="flex justify-end">
                    <button type="submit" disabled={savingKb} className="btn-primary text-xs">
                      {savingKb ? "Saving…" : "Add entry"}
                    </button>
                  </div>
                </form>
              )}

              {!entries.length ? (
                <p className="py-8 text-center text-sm text-[#566573]">
                  No knowledge entries yet.
                </p>
              ) : (
                <div className="divide-y divide-[#EDF1F4] rounded border border-[#DCE3E8]">
                  {entries.map((entry) => {
                    const isEditing = editingKbId === entry.id;
                    if (isEditing) {
                      return (
                        <form
                          key={entry.id}
                          onSubmit={(e) => handleSaveKbEdit(e, entry.id)}
                          className="space-y-2.5 bg-[#F6F8F9] p-4"
                        >
                          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                            <input
                              className="input-field py-1.5 text-xs sm:col-span-2"
                              value={editKbTitle}
                              onChange={(e) => setEditKbTitle(e.target.value)}
                              required
                            />
                            <select
                              className="input-field py-1.5 text-xs capitalize"
                              value={editKbCategory}
                              onChange={(e) => setEditKbCategory(e.target.value)}
                            >
                              {KB_CATEGORIES.map((c) => (
                                <option key={c} value={c}>
                                  {c}
                                </option>
                              ))}
                            </select>
                          </div>
                          <textarea
                            rows={2}
                            className="input-field py-1.5 text-xs"
                            value={editKbContent}
                            onChange={(e) => setEditKbContent(e.target.value)}
                            required
                          />
                          <div className="flex justify-end gap-2">
                            <button
                              type="button"
                              onClick={() => setEditingKbId(null)}
                              className="btn-secondary px-2.5 py-1 text-xs"
                            >
                              Cancel
                            </button>
                            <button type="submit" className="btn-primary px-2.5 py-1 text-xs">
                              <Check className="h-3.5 w-3.5" /> Save
                            </button>
                          </div>
                        </form>
                      );
                    }

                    return (
                      <div key={entry.id} className="p-4">
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="rounded border border-[#DCE3E8] bg-[#F6F8F9] px-1.5 py-0.5 text-[11px] capitalize text-[#566573]">
                              {entry.category}
                            </span>
                            <span className="text-sm font-medium text-[#18222B]">
                              {entry.title}
                            </span>
                          </div>
                          <div className="flex shrink-0 items-center gap-1">
                            <button
                              type="button"
                              onClick={() => startEditKb(entry)}
                              className="rounded p-1.5 text-[#566573] hover:bg-[#F6F8F9] hover:text-[#0F6E6E]"
                              title="Edit entry"
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDeleteKb(entry.id)}
                              className="rounded p-1.5 text-[#566573] hover:bg-[#FDF5F5] hover:text-[#A82A2A]"
                              title="Delete entry"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                        <p className="mt-1.5 text-sm leading-relaxed text-[#566573]">
                          {entry.content}
                        </p>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
