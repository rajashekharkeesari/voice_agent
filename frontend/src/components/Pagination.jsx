"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";

export default function Pagination({
  page,
  pageSize,
  total,
  onPageChange,
  disabled = false,
  compact = false,
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const start = total === 0 ? 0 : (safePage - 1) * pageSize + 1;
  const end = Math.min(total, safePage * pageSize);

  if (total <= pageSize && safePage === 1) {
    return null;
  }

  return (
    <div
      className={`flex items-center justify-between gap-2 border-t border-[#DCE3E8] bg-[#F6F8F9] text-xs text-[#566573] ${
        compact ? "px-3 py-2" : "px-4 py-2.5"
      }`}
    >
      <span className="font-mono tabular-nums">
        {start}–{end} of {total}
      </span>
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => onPageChange(safePage - 1)}
          disabled={disabled || safePage <= 1}
          aria-label="Previous page"
          className="inline-flex items-center gap-0.5 rounded border border-[#DCE3E8] bg-white px-2 py-1 text-xs font-medium text-[#18222B] hover:bg-[#EDF1F4] disabled:cursor-not-allowed disabled:opacity-40"
        >
          <ChevronLeft className="h-3.5 w-3.5" />
          {!compact && "Prev"}
        </button>
        <span className="px-1.5 font-mono text-[11px] tabular-nums text-[#18222B]">
          {safePage}/{totalPages}
        </span>
        <button
          type="button"
          onClick={() => onPageChange(safePage + 1)}
          disabled={disabled || safePage >= totalPages}
          aria-label="Next page"
          className="inline-flex items-center gap-0.5 rounded border border-[#DCE3E8] bg-white px-2 py-1 text-xs font-medium text-[#18222B] hover:bg-[#EDF1F4] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {!compact && "Next"}
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}
