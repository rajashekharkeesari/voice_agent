"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

const TONES = ["warm", "professional", "friendly", "calm", "crisp"];
const FORMALITIES = ["formal", "neutral", "casual"];
const VERBOSITIES = ["brief", "normal"];
const PACES = ["slow", "normal", "fast"];
const CONFIRM_STYLES = ["explicit", "light"];
const FILLER_SETS = ["clinical", "retail", "support", "neutral"];
const LANGUAGE_MIXES = [
  { value: "keep_english_terms", label: "Keep English terms in Hindi/Telugu" },
  { value: "translate", label: "Translate all terms" },
];

export default function PersonaPanel({ agent, onSaved }) {
  const { toast } = useToast();
  const [tone, setTone] = useState("warm");
  const [formality, setFormality] = useState("formal");
  const [verbosity, setVerbosity] = useState("brief");
  const [maxChars, setMaxChars] = useState(220);
  const [pace, setPace] = useState("normal");
  const [confirmStyle, setConfirmStyle] = useState("explicit");
  const [fillerSet, setFillerSet] = useState("neutral");
  const [ttsSpeed, setTtsSpeed] = useState(1.0);
  const [languageMix, setLanguageMix] = useState("keep_english_terms");
  const [saving, setSaving] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [preview, setPreview] = useState(null);

  useEffect(() => {
    const p = agent?.persona || {};
    setTone(p.tone || "warm");
    setFormality(p.formality || "formal");
    setVerbosity(p.verbosity || "brief");
    setMaxChars(p.max_reply_chars || 220);
    setPace(p.pace || "normal");
    setConfirmStyle(p.confirm_style || "explicit");
    setFillerSet(p.filler_set || "neutral");
    setTtsSpeed(p.tts_speed ?? 1.0);
    setLanguageMix(p.language_mix || "keep_english_terms");
    setPreview(null);
  }, [agent?.id, agent?.persona]);

  if (!agent) {
    return <p className="py-8 text-center text-xs text-[#566573]">Select an agent to configure voice style.</p>;
  }

  const payload = () => ({
    tone,
    formality,
    verbosity,
    max_reply_chars: Number(maxChars) || 220,
    pace,
    confirm_style: confirmStyle,
    filler_set: fillerSet,
    tts_speed: Number(ttsSpeed) || 1.0,
    language_mix: languageMix,
  });

  const handleSave = async (e) => {
    e.preventDefault();
    setSaving(true);
    try {
      await apiFetch(`/api/agents/${agent.id}`, {
        method: "PATCH",
        body: JSON.stringify({ persona: payload() }),
      });
      toast("Persona settings saved.", "success");
      if (onSaved) await onSaved();
    } catch (err) {
      toast(`Could not save persona: ${err.message}`, "error");
    } finally {
      setSaving(false);
    }
  };

  const handlePreview = async () => {
    setPreviewing(true);
    try {
      const data = await apiFetch(`/api/agents/${agent.id}/persona-preview`, {
        method: "POST",
        body: JSON.stringify(payload()),
      });
      setPreview(data);
    } catch (err) {
      toast(`Could not generate preview: ${err.message}`, "error");
    } finally {
      setPreviewing(false);
    }
  };

  return (
    <div className="space-y-4">
      <form onSubmit={handleSave} className="space-y-3 rounded border border-[#DCE3E8] bg-[#F6F8F9] p-4">
        <div className="text-xs font-medium text-[#18222B]">Voice style &amp; persona</div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs text-[#566573]">Tone</label>
            <select className="input-field capitalize" value={tone} onChange={(e) => setTone(e.target.value)}>
              {TONES.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-[#566573]">Formality</label>
            <select className="input-field capitalize" value={formality} onChange={(e) => setFormality(e.target.value)}>
              {FORMALITIES.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-[#566573]">Verbosity</label>
            <select className="input-field capitalize" value={verbosity} onChange={(e) => setVerbosity(e.target.value)}>
              {VERBOSITIES.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-[#566573]">Pace</label>
            <select className="input-field capitalize" value={pace} onChange={(e) => setPace(e.target.value)}>
              {PACES.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-[#566573]">Confirm style</label>
            <select className="input-field capitalize" value={confirmStyle} onChange={(e) => setConfirmStyle(e.target.value)}>
              {CONFIRM_STYLES.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-[#566573]">Filler set</label>
            <select className="input-field capitalize" value={fillerSet} onChange={(e) => setFillerSet(e.target.value)}>
              {FILLER_SETS.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs text-[#566573]">Max reply chars</label>
            <input type="number" min={80} max={600} className="input-field" value={maxChars} onChange={(e) => setMaxChars(e.target.value)} />
          </div>
          <div>
            <label className="mb-1 block text-xs text-[#566573]">TTS speed</label>
            <input type="number" step="0.05" min={0.75} max={1.35} className="input-field" value={ttsSpeed} onChange={(e) => setTtsSpeed(e.target.value)} />
          </div>
          <div>
            <label className="mb-1 block text-xs text-[#566573]">Language mix</label>
            <select className="input-field" value={languageMix} onChange={(e) => setLanguageMix(e.target.value)}>
              {LANGUAGE_MIXES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
            </select>
          </div>
        </div>

        <div className="flex flex-wrap gap-2 pt-1">
          <button type="submit" disabled={saving} className="btn-primary">
            {saving ? "Saving…" : "Save persona"}
          </button>
          <button type="button" onClick={handlePreview} disabled={previewing} className="btn-secondary">
            {previewing ? "Generating…" : "Preview tone"}
          </button>
        </div>
      </form>

      {preview && (
        <div className="space-y-2 rounded border border-[#B8DADA] bg-[#EEF6F6] p-4 text-xs text-[#18222B]">
          <div className="font-semibold text-[#0F6E6E]">Preview output</div>
          <div><span className="font-medium">Greeting:</span> {preview.greeting}</div>
          <ul className="list-disc space-y-1 pl-4">
            {(preview.samples || []).map((s, i) => <li key={i}>{s}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}
