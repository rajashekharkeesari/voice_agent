"use client";

const BAR_WEIGHTS = [0.35, 0.55, 0.85, 1, 0.72, 0.95, 0.62, 0.45, 0.8, 0.52];

export default function WaveformBars({ level = 0, active = false, muted = false }) {
  const clamped = muted ? 0 : Math.min(1, Math.max(0, level || 0));

  return (
    <div className="flex h-6 items-center gap-[3px]" title="Microphone level">
      {BAR_WEIGHTS.map((weight, idx) => {
        const pct = active
          ? Math.max(18, Math.min(100, Math.round((0.15 + clamped * 1.45) * weight * 100)))
          : 18;
        return (
          <span
            key={idx}
            className={`w-[3px] rounded-sm transition-all duration-75 ${
              muted
                ? "bg-[#A66300]/50"
                : active
                  ? "bg-[#0F6E6E]"
                  : "bg-[#DCE3E8]"
            }`}
            style={{ height: `${pct}%` }}
          />
        );
      })}
    </div>
  );
}
