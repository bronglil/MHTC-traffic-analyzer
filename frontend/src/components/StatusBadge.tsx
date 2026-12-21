import type { AnalysisStatus } from "../lib/api";

const STYLES: Record<AnalysisStatus, { cls: string; icon: string; label: string }> = {
  // Flat colour blocks with an ink outline; the same light fills in dark mode keep the ink text readable.
  queued: { cls: "bg-[#e8e4da] text-[#141414]", icon: "◷", label: "Queued" },
  running: { cls: "bg-[#9fd3ff] text-[#141414]", icon: "◔", label: "Running" },
  completed: { cls: "bg-[#90ee90] text-[#141414]", icon: "✓", label: "Completed" },
  failed: { cls: "bg-[#ff9b8f] text-[#141414]", icon: "!", label: "Failed" },
  cancelled: { cls: "bg-[#ffd98a] text-[#141414]", icon: "■", label: "Cancelled" },
};

export default function StatusBadge({ status, progress }: { status: AnalysisStatus; progress?: number }) {
  const s = STYLES[status];
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border-2 border-[#141414] px-2 py-0.5 text-xs font-bold ${s.cls}`}>
      <span aria-hidden>{s.icon}</span>
      {s.label}
      {status === "running" && progress !== undefined && ` ${Math.round(progress * 100)}%`}
    </span>
  );
}
