"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  Stethoscope,
  Sparkles,
  ArrowRight,
  ArrowLeft,
  Check,
  BookOpen,
  Plus,
  Trash2,
  Rocket,
  Building2,
  Smile,
  FlaskConical,
  Scissors,
  Headset,
  FilePlus2,
} from "lucide-react";
import { AGENT_TEMPLATES } from "@/lib/templates";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

const TEMPLATE_ICONS = {
  hospital: Building2,
  dental: Smile,
  clinic: FlaskConical,
  salon: Scissors,
  service: Headset,
  blank: FilePlus2,
};

const KB_CATEGORIES = ["faq", "pricing", "insurance", "directions", "prep", "policy"];

const STEPS = [
  { id: 1, title: "Template" },
  { id: 2, title: "Briefing" },
  { id: 3, title: "Knowledge" },
  { id: 4, title: "Launch" },
];

export default function OnboardingPage() {
  const router = useRouter();
  const { toast } = useToast();

  const [step, setStep] = useState(1);
  const [templateId, setTemplateId] = useState("hospital");
  const [businessName, setBusinessName] = useState(AGENT_TEMPLATES[0].defaultBusiness);
  const [agentName, setAgentName] = useState(AGENT_TEMPLATES[0].defaultAgent);
  const [businessType, setBusinessType] = useState(AGENT_TEMPLATES[0].businessType);
  const [greetingText, setGreetingText] = useState(AGENT_TEMPLATES[0].greeting);
  const [instructions, setInstructions] = useState(AGENT_TEMPLATES[0].instructions);

  // Knowledge entries queued to save after agent creation
  const [kbItems, setKbItems] = useState(AGENT_TEMPLATES[0].suggestedKb);
  const [newTitle, setNewTitle] = useState("");
  const [newCategory, setNewCategory] = useState("faq");
  const [newContent, setNewContent] = useState("");

  const [creating, setCreating] = useState(false);

  const selectTemplate = (tpl) => {
    setTemplateId(tpl.id);
    setBusinessName(tpl.defaultBusiness);
    setAgentName(tpl.defaultAgent);
    setBusinessType(tpl.businessType);
    setGreetingText(tpl.greeting);
    setInstructions(tpl.instructions);
    setKbItems(tpl.suggestedKb.map((k) => ({ ...k })));
  };

  const addKbItem = (e) => {
    e.preventDefault();
    if (!newTitle.trim() || !newContent.trim()) return;
    setKbItems((prev) => [
      ...prev,
      { title: newTitle.trim(), category: newCategory, content: newContent.trim() },
    ]);
    setNewTitle("");
    setNewContent("");
  };

  const removeKbItem = (idx) => {
    setKbItems((prev) => prev.filter((_, i) => i !== idx));
  };

  const handleLaunch = async () => {
    if (!businessName.trim() || !agentName.trim()) {
      toast("Please enter both a business name and an agent name.", "error");
      setStep(2);
      return;
    }
    setCreating(true);
    try {
      const created = await apiFetch("/api/agents", {
        method: "POST",
        body: JSON.stringify({
          business_name: businessName.trim(),
          agent_name: agentName.trim(),
          business_type: businessType,
          greeting_text: greetingText.trim(),
          custom_instructions: instructions.trim(),
          activate: true,
        }),
      });

      // Save all queued knowledge base entries in parallel
      if (kbItems.length > 0) {
        await Promise.allSettled(
          kbItems.map((entry) =>
            apiFetch(`/api/agents/${created.id}/knowledge`, {
              method: "POST",
              body: JSON.stringify(entry),
            }),
          ),
        );
      }

      toast(`${created.agent_name} is ready! Starting test studio…`, "success");
      router.push("/call");
    } catch (err) {
      toast(`Could not create agent: ${err.message}`, "error");
    } finally {
      setCreating(false);
    }
  };

  const canProceedStep2 = businessName.trim().length > 0 && agentName.trim().length > 0;

  return (
    <div className="min-h-screen bg-[#f3f6f9] bg-grid-subtle px-4 py-8 sm:px-6 lg:py-12">
      <div className="mx-auto max-w-4xl">
        {/* Top brand bar */}
        <div className="mb-8 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#0F6E6E] text-slate-950">
              <Stethoscope className="h-5 w-5" strokeWidth={2.2} />
            </div>
            <div>
              <div className="text-sm font-semibold text-[#18222B]">CareVoice AI</div>
              <div className="text-xs text-[#566573]">Create your AI voice agent</div>
            </div>
          </div>
          <Link href="/" className="btn-secondary !py-1.5 !text-xs">
            Skip to Dashboard
          </Link>
        </div>

        {/* Stepper */}
        <div className="mb-8 flex items-center justify-between gap-2 rounded-md border border-[#DCE3E8] bg-white/95 p-3">
          {STEPS.map((s, idx) => {
            const done = step > s.id;
            const active = step === s.id;
            return (
              <div key={s.id} className="flex flex-1 items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    if (s.id < step || (s.id <= 3 && canProceedStep2)) setStep(s.id);
                  }}
                  className={`flex items-center gap-2 rounded-xl px-2.5 py-1.5 text-xs font-medium transition sm:px-3 ${
                    active
                      ? "bg-[#EBF4F4] text-[#0F6E6E] ring-1 ring-emerald-500/30"
                      : done
                        ? "text-[#0F6E6E]"
                        : "text-[#566573]"
                  }`}
                >
                  <span
                    className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold ${
                      done
                        ? "bg-[#0F6E6E] text-white"
                        : active
                          ? "bg-emerald-500/25 text-emerald-800"
                          : "bg-[#EDF1F4] text-[#566573]"
                    }`}
                  >
                    {done ? <Check className="h-3 w-3" /> : s.id}
                  </span>
                  <span className="hidden sm:inline">{s.title}</span>
                </button>
                {idx < STEPS.length - 1 && (
                  <div
                    className={`h-[1px] flex-1 ${
                      step > s.id ? "bg-emerald-500/50" : "bg-white/[0.07]"
                    }`}
                  />
                )}
              </div>
            );
          })}
        </div>

        {/* Step 1: Choose Template */}
        {step === 1 && (
          <div className="space-y-6">
            <div className="text-center">
              <div className="mb-2 inline-flex items-center gap-1.5 rounded-full border border-[#B8DADA] bg-[#EBF4F4] px-3 py-1 text-[11px] font-medium text-[#0F6E6E]">
                <Sparkles className="h-3 w-3" /> Ready in under 2 minutes
              </div>
              <h1 className="text-2xl font-semibold tracking-tight text-[#18222B] sm:text-3xl">
                What kind of voice agent are you building?
              </h1>
              <p className="mt-2 text-sm text-[#566573]">
                Pick a template to pre-fill greetings, behavior rules, and starter FAQs — or start blank.
              </p>
            </div>

            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
              {AGENT_TEMPLATES.map((tpl) => {
                const Icon = TEMPLATE_ICONS[tpl.id] || Building2;
                const selected = templateId === tpl.id;
                return (
                  <button
                    key={tpl.id}
                    type="button"
                    onClick={() => selectTemplate(tpl)}
                    className={`glass-card relative flex flex-col items-start rounded-md p-5 text-left transition ${
                      selected
                        ? "border-[#B8DADA] bg-[#EBF4F4] ring-1 ring-emerald-500/30"
                        : "hover:border-white/20"
                    }`}
                  >
                    <div className="mb-3 flex w-full items-center justify-between">
                      <span
                        className={`flex h-10 w-10 items-center justify-center rounded-xl border ${
                          selected
                            ? "border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]"
                            : "border-[#DCE3E8] bg-[#EDF1F4] text-[#18222B]"
                        }`}
                      >
                        <Icon className="h-5 w-5" />
                      </span>
                      {tpl.badge && (
                        <span className="rounded-full bg-[#EBF4F4] px-2 py-0.5 text-[10px] font-medium text-[#0F6E6E]">
                          {tpl.badge}
                        </span>
                      )}
                    </div>
                    <div className="text-sm font-semibold text-[#18222B]">{tpl.label}</div>
                    <p className="mt-1.5 text-xs leading-relaxed text-[#566573]">
                      {tpl.description}
                    </p>
                  </button>
                );
              })}
            </div>

            <div className="flex justify-end pt-2">
              <button type="button" onClick={() => setStep(2)} className="btn-primary px-6">
                Continue <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {/* Step 2: Identity & Plain-Language Briefing */}
        {step === 2 && (
          <div className="glass-card space-y-5 rounded-md p-6 sm:p-8">
            <div>
              <h1 className="text-xl font-semibold text-[#18222B] sm:text-2xl">
                Give your agent a name and brief
              </h1>
              <p className="mt-1 text-sm text-[#566573]">
                Write instructions in plain language — just like onboarding a real receptionist.
              </p>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-[#18222B]">
                  Business / Hospital Name *
                </label>
                <input
                  className="input-field"
                  placeholder="e.g. City Care Hospital"
                  value={businessName}
                  onChange={(e) => setBusinessName(e.target.value)}
                  required
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-[#18222B]">
                  Agent Name *
                </label>
                <input
                  className="input-field"
                  placeholder="e.g. Mia"
                  value={agentName}
                  onChange={(e) => setAgentName(e.target.value)}
                  required
                />
              </div>
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-[#18222B]">
                First Greeting (what the caller hears first)
              </label>
              <input
                className="input-field"
                placeholder="Hello! Thank you for calling…"
                value={greetingText}
                onChange={(e) => setGreetingText(e.target.value)}
              />
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-[#18222B]">
                Plain-Language Instructions &amp; Boundaries
              </label>
              <textarea
                rows={4}
                className="input-field leading-relaxed"
                placeholder="Describe who the agent represents, what info it should collect, and what it must never promise…"
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
              />
              <div className="mt-3 rounded-xl border border-[#B8DADA] bg-[#EBF4F4] px-4 py-3 text-xs text-[#18222B]">
                <div className="font-semibold text-[#0F6E6E]">
                  Core rules always applied automatically (cannot be overridden):
                </div>
                <ul className="mt-1.5 list-disc space-y-1 pl-4 text-[#566573]">
                  <li>Short spoken replies (70–120 chars), one question at a time, no markdown or emojis.</li>
                  <li>Replies in the caller&apos;s language (English + Indian languages) and never reads out internal IDs.</li>
                  <li>Never invents doctor slots, prices, or policies; reads back details before confirming bookings.</li>
                  <li>Never gives medical diagnoses — escalates emergencies and offers doctor consultation or callback.</li>
                </ul>
              </div>
            </div>

            <div className="flex items-center justify-between pt-2">
              <button type="button" onClick={() => setStep(1)} className="btn-secondary">
                <ArrowLeft className="h-4 w-4" /> Back
              </button>
              <button
                type="button"
                disabled={!canProceedStep2}
                onClick={() => setStep(3)}
                className="btn-primary px-6"
              >
                Continue <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {/* Step 3: Ground Knowledge Base */}
        {step === 3 && (
          <div className="glass-card space-y-5 rounded-md p-6 sm:p-8">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h1 className="flex items-center gap-2 text-xl font-semibold text-[#18222B] sm:text-2xl">
                  <BookOpen className="h-5 w-5 text-[#0F6E6E]" />
                  Teach your agent key facts
                </h1>
                <p className="mt-1 text-sm text-[#566573]">
                  Add timings, pricing, insurance, or policies so {agentName || "your agent"} answers accurately without guessing. (Optional)
                </p>
              </div>
              <span className="rounded-full bg-[#EDF1F4] px-2.5 py-1 font-mono text-xs text-[#18222B]">
                {kbItems.length} added
              </span>
            </div>

            <form
              onSubmit={addKbItem}
              className="space-y-3 rounded-xl border border-[#DCE3E8] bg-[#F6F8F9] p-4"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <input
                  className="input-field sm:col-span-2"
                  placeholder="Title (e.g. Consultation Fee)"
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                />
                <select
                  className="input-field capitalize"
                  value={newCategory}
                  onChange={(e) => setNewCategory(e.target.value)}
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
                placeholder="Exact answer the agent should share…"
                value={newContent}
                onChange={(e) => setNewContent(e.target.value)}
              />
              <div className="flex justify-end">
                <button type="submit" className="btn-secondary !py-1.5 !text-xs">
                  <Plus className="h-3.5 w-3.5" /> Add Fact
                </button>
              </div>
            </form>

            {kbItems.length > 0 && (
              <div className="space-y-2.5">
                {kbItems.map((item, idx) => (
                  <div
                    key={idx}
                    className="flex items-start justify-between gap-3 rounded-xl border border-[#DCE3E8] bg-[#F6F8F9] px-4 py-3"
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="rounded-full bg-[#EBF4F4] px-2 py-0.5 text-[10px] font-medium uppercase text-[#0F6E6E]">
                          {item.category}
                        </span>
                        <span className="text-sm font-medium text-[#18222B]">{item.title}</span>
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-[#566573]">
                        {item.content}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => removeKbItem(idx)}
                      className="rounded-lg p-1.5 text-[#566573] hover:bg-[#FDF5F5] hover:text-[#A82A2A]"
                      title="Remove"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div className="flex items-center justify-between pt-2">
              <button type="button" onClick={() => setStep(2)} className="btn-secondary">
                <ArrowLeft className="h-4 w-4" /> Back
              </button>
              <button type="button" onClick={() => setStep(4)} className="btn-primary px-6">
                Review &amp; Launch <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {/* Step 4: Review & Launch */}
        {step === 4 && (
          <div className="glass-card space-y-6 rounded-md p-6 sm:p-8">
            <div className="text-center">
              <div className="mx-auto mb-3 flex h-14 w-14 items-center justify-center rounded-md border border-[#B8DADA] bg-[#EBF4F4] text-[#0F6E6E]">
                <Rocket className="h-7 w-7" />
              </div>
              <h1 className="text-2xl font-semibold text-[#18222B]">
                {agentName} is ready to test
              </h1>
              <p className="mt-1 text-sm text-[#566573]">
                Clicking below activates your agent and opens the live browser voice simulator.
              </p>
            </div>

            <div className="space-y-3 rounded-xl border border-[#DCE3E8] bg-[#F6F8F9] p-5 text-sm">
              <div className="flex justify-between gap-4 border-b border-[#DCE3E8] pb-2.5">
                <span className="text-[#566573]">Business</span>
                <span className="font-medium text-[#18222B]">{businessName}</span>
              </div>
              <div className="flex justify-between gap-4 border-b border-[#DCE3E8] pb-2.5">
                <span className="text-[#566573]">Agent Name</span>
                <span className="font-medium text-[#0F6E6E]">{agentName}</span>
              </div>
              <div className="flex justify-between gap-4 border-b border-[#DCE3E8] pb-2.5">
                <span className="text-[#566573]">Type</span>
                <span className="capitalize text-[#18222B]">{businessType}</span>
              </div>
              <div className="flex justify-between gap-4 border-b border-[#DCE3E8] pb-2.5">
                <span className="text-[#566573]">Knowledge Base Facts</span>
                <span className="font-mono text-[#18222B]">{kbItems.length}</span>
              </div>
              {greetingText && (
                <div className="pt-1">
                  <div className="mb-1 text-xs text-[#566573]">Greeting</div>
                  <div className="rounded-lg bg-[#F6F8F9] px-3 py-2 text-xs italic text-[#18222B]">
                    &ldquo;{greetingText}&rdquo;
                  </div>
                </div>
              )}
            </div>

            <div className="flex items-center justify-between pt-2">
              <button type="button" onClick={() => setStep(3)} className="btn-secondary">
                <ArrowLeft className="h-4 w-4" /> Back
              </button>
              <button
                type="button"
                disabled={creating}
                onClick={handleLaunch}
                className="btn-primary px-6 py-2.5 text-sm font-semibold"
              >
                <Rocket className="h-4 w-4" />
                {creating ? "Creating Agent…" : "Create & Test Agent"}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
