import { useCallback, useEffect, useState } from "react";
import { api, formatDuration, formatPlate, type PlateFilter, type PlateListing, type PlateRecord } from "../lib/api";
import { VEHICLE_LABELS } from "../lib/vehicles";

const FILTERS: { key: PlateFilter; label: string }[] = [
  { key: "needs_check", label: "To check" },
  { key: "missed", label: "Missed" },
  { key: "review", label: "Unsure" },
  { key: "read", label: "Read" },
  { key: "manual", label: "Typed in" },
  { key: "all", label: "All" },
];

const STATUS_STYLE: Record<string, string> = {
  read: "bg-emerald-100 text-emerald-800",
  review: "bg-amber-100 text-amber-800",
  missed: "bg-rose-100 text-rose-800",
  manual: "bg-sky-100 text-sky-800",
};
const STATUS_LABEL: Record<string, string> = { read: "Read", review: "Unsure", missed: "Missed", manual: "Typed in" };

/** Number plates of counted vehicles; missed / unsure ones show a picture so the plate can be typed in. */
export default function PlatesPanel({ analysisId, keep }: {
  analysisId: string;
  keep: (p: PlateRecord) => boolean; // the dashboard's area / vehicle-type filters
}) {
  const [filter, setFilter] = useState<PlateFilter>("needs_check");
  const [data, setData] = useState<PlateListing | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api.plates(analysisId, filter, 5000).then(setData).catch((e) => setError(String(e.message ?? e)));
  }, [analysisId, filter]);
  useEffect(load, [load]);

  if (error) return <div className="card p-4 text-sm text-rose-700">{error}</div>;
  if (!data) return <div className="card p-4 text-sm text-ink-3">Loading plates…</div>;
  if (!data.enabled) {
    return (
      <div className="card p-4 text-sm text-ink-2">
        Number plates were not read in this run. Tick <b>Read number plates (ANPR)</b> in the settings and run again.
      </div>
    );
  }
  const s = data.summary;
  const items = data.items.filter(keep);
  const onSaved = (p: PlateRecord) => {
    setData((d) => d && { ...d, items: d.items.map((x) => (x.track_id === p.track_id ? p : x)) });
    // refresh counts (and drop the vehicle from "To check") in the background
    api.plates(analysisId, filter, 5000).then((d) => setData((cur) => cur && { ...cur, summary: d.summary }));
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-3">
        <Stat label="Vehicles" value={s.total} />
        <Stat label="Read" value={s.by_status.read ?? 0} />
        <Stat label="To check" value={(s.by_status.review ?? 0) + (s.by_status.missed ?? 0)}
          sub={`${s.by_status.missed ?? 0} missed · ${s.by_status.review ?? 0} unsure`} />
        <Stat label="Typed in" value={s.by_status.manual ?? 0} />
        <Stat label="Entering site" value={s.by_site_direction.in ?? 0} />
        <Stat label="Leaving site" value={s.by_site_direction.out ?? 0} />
        {s.reversing > 0 && <Stat label="Reversing" value={s.reversing} />}
      </div>

      <div className="flex flex-wrap gap-1" role="group" aria-label="Plate filter">
        {FILTERS.map((f) => (
          <button key={f.key} className={`btn ${filter === f.key ? "btn-primary" : ""}`} aria-pressed={filter === f.key}
            onClick={() => setFilter(f.key)}>
            {f.label}
          </button>
        ))}
      </div>

      {items.length === 0 ? (
        <div className="card p-4 text-sm text-ink-3">
          {filter === "needs_check" ? "Nothing left to check — every counted vehicle has a plate." : "No vehicles here."}
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {items.map((p) => <PlateCard key={p.track_id} analysisId={analysisId} plate={p} onSaved={onSaved} />)}
        </div>
      )}
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value: number; sub?: string }) {
  return (
    <div className="card min-w-[8rem] flex-1 p-3">
      <div className="text-xs text-ink-3">{label}</div>
      <div className="text-2xl font-semibold tabular-nums">{value}</div>
      {sub && <div className="text-xs text-ink-3">{sub}</div>}
    </div>
  );
}

function describeDirection(p: PlateRecord): string {
  const parts: string[] = [];
  if (p.view) parts.push(p.view === "front" ? "Front seen" : "Rear seen");
  if (p.movement) parts.push(p.movement === "towards" ? "coming towards camera" : "going away from camera");
  if (p.reversing) parts.push("REVERSING");
  return parts.join(" · ") || "Direction unknown";
}

function PlateCard({ analysisId, plate: p, onSaved }: {
  analysisId: string; plate: PlateRecord; onSaved: (p: PlateRecord) => void;
}) {
  const [value, setValue] = useState(p.manual_plate ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const status = p.manual_plate ? "manual" : p.status;

  const save = async (v: string | null) => {
    setSaving(true);
    setError(null);
    try {
      const saved = await api.setPlate(analysisId, p.track_id, v);
      setValue(saved.manual_plate ?? "");
      onSaved(saved);
    } catch (e: any) {
      setError(e.message ?? String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="card overflow-hidden" data-testid="plate-card">
      <div className="relative bg-black/80">
        {p.snapshot_url ? (
          <a href={p.snapshot_url} target="_blank" rel="noreferrer">
            <img src={p.snapshot_url} alt={`Vehicle #${p.track_id}`} loading="lazy"
              className="mx-auto max-h-56 w-full object-contain" />
          </a>
        ) : (
          <div className="flex h-40 items-center justify-center text-xs text-white/70">No picture</div>
        )}
        <span className={`absolute left-2 top-2 rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[status]}`}>
          {STATUS_LABEL[status]}
        </span>
        {p.site_direction && (
          <span className="absolute right-2 top-2 rounded bg-white/90 px-2 py-0.5 text-xs font-medium text-ink">
            {p.site_direction === "in" ? "→ Entering site" : "← Leaving site"}
          </span>
        )}
      </div>
      <div className="space-y-2 p-3 text-sm">
        <div className="flex items-center justify-between gap-2">
          <span className="text-ink-2">
            #{p.track_id} · {VEHICLE_LABELS[p.vehicle_type] ?? p.vehicle_type} · {formatDuration(p.first_time)}
          </span>
          {p.plate_image_url && <img src={p.plate_image_url} alt="Plate" className="h-8 rounded border border-line" />}
        </div>
        <div className="text-xs text-ink-3">{describeDirection(p)}{p.areas.length ? ` · ${p.areas.join(", ")}` : ""}</div>
        {p.plate && (
          <div className="text-xs text-ink-2">
            Machine read: <span className="font-mono font-semibold">{formatPlate(p.plate)}</span>{" "}
            ({Math.round(p.confidence * 100)}% · {p.reads} read{p.reads === 1 ? "" : "s"})
            {p.candidates.length > 1 && (
              <> · also {p.candidates.slice(1).map((c) => formatPlate(c.plate)).join(", ")}</>
            )}
          </div>
        )}
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); save(value.trim() || null); }}>
          <input className="input flex-1 font-mono uppercase" placeholder={p.plate ? formatPlate(p.plate) : "Type plate"}
            aria-label={`Plate for vehicle ${p.track_id}`} value={value} maxLength={16}
            onChange={(e) => setValue(e.target.value.toUpperCase())} />
          <button className="btn btn-primary" disabled={saving || !value.trim()} type="submit">Save</button>
          {p.status !== "read" && !p.manual_plate && p.plate && (
            <button type="button" className="btn" disabled={saving} title="Accept the machine read"
              onClick={() => save(p.plate)}>✓</button>
          )}
          {p.manual_plate && (
            <button type="button" className="btn" disabled={saving} onClick={() => save(null)}>Clear</button>
          )}
        </form>
        {p.manual_plate && <div className="text-xs text-sky-700">Final plate: <b className="font-mono">{formatPlate(p.final_plate)}</b></div>}
        {error && <div className="text-xs text-rose-700">{error}</div>}
      </div>
    </div>
  );
}
