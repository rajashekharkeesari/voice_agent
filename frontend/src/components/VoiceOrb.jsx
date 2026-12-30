"use client";

import { Mic, Volume2, Loader2, AlertTriangle, Phone } from "lucide-react";

const STATE_STYLES = {
  idle: {
    border: "border-[#DCE3E8]",
    bg: "bg-[#F6F8F9]",
    iconColor: "text-[#566573]",
    ring: "border-[#DCE3E8]",
    Icon: Phone,
  },
  connecting: {
    border: "border-[#E5C99A]",
    bg: "bg-[#FDF6E9]",
    iconColor: "text-[#A66300]",
    ring: "border-[#E5C99A]",
    Icon: Loader2,
  },
  connected: {
    border: "border-[#0F6E6E]",
    bg: "bg-[#EBF4F4]",
    iconColor: "text-[#0F6E6E]",
    ring: "border-[#0F6E6E]",
    Icon: Mic,
  },
  speaking: {
    border: "border-[#0F6E6E]",
    bg: "bg-[#0F6E6E]",
    iconColor: "text-white",
    ring: "border-[#0F6E6E]",
    Icon: Volume2,
  },
  error: {
    border: "border-[#E6C5C5]",
    bg: "bg-[#FDF5F5]",
    iconColor: "text-[#A82A2A]",
    ring: "border-[#E6C5C5]",
    Icon: AlertTriangle,
  },
};

export default function VoiceOrb({ state = "idle", audioLevel = 0 }) {
  const cfg = STATE_STYLES[state] || STATE_STYLES.idle;
  const Icon = cfg.Icon;
  const clamped = Math.min(1, Math.max(0, audioLevel || 0));
  const scale = state === "connected" || state === "speaking" ? 1 + clamped * 0.08 : 1;
  const pulseActive = state === "connected" || state === "speaking";

  return (
    <div className="relative flex h-44 w-44 items-center justify-center">
      {pulseActive && (
        <div
          className={`pointer-events-none absolute h-32 w-32 rounded-full border ${cfg.ring} animate-ring-subtle`}
        />
      )}
      <div
        className={`flex h-28 w-28 items-center justify-center rounded-full border-2 transition-colors duration-200 ${cfg.border} ${cfg.bg}`}
        style={{ transform: `scale(${scale})` }}
      >
        <Icon
          className={`h-9 w-9 ${cfg.iconColor} ${state === "connecting" ? "animate-spin" : ""}`}
          strokeWidth={1.75}
        />
      </div>
    </div>
  );
}
