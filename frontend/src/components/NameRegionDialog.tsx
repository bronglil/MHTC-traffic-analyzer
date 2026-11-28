import { useEffect, useRef, useState } from "react";
import type { RegionKind } from "../lib/api";

export interface RegionDetails {
  name: string;
  label_forward: string;
  label_backward: string;
  direction_mode?: "auto" | "sides";
}

interface Props {
  kind: RegionKind;
  color: string;
  defaultName: string;
  existingNames: string[];
  onSave: (details: RegionDetails) => void;
  onCancel: () => void;
}

/** Popup shown right after a road / area / line is drawn, to give it a name. */
export default function NameRegionDialog({ kind, color, defaultName, existingNames, onSave, onCancel }: Props) {
  const [name, setName] = useState("");
  // Lines: In/Out is worked out from whether vehicles show their front (coming towards the
  // camera) or rear; "sides" labels by which side of the drawn line a vehicle crosses to.
  const [mode, setMode] = useState<"auto" | "sides">("auto");
  const [fwd, setFwd] = useState("In");
  const [bwd, setBwd] = useState("Out");
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => inputRef.current?.focus(), []);

  const finalName = name.trim() || defaultName;
  const duplicate = existingNames.some((n) => n.toLowerCase() === finalName.toLowerCase());

  const save = () => {
    if (duplicate) return;
    onSave(kind === "line"
      ? { name: finalName, label_forward: fwd.trim() || (mode === "auto" ? "In" : "A→B"),
          label_backward: bwd.trim() || (mode === "auto" ? "Out" : "B→A"), direction_mode: mode }
      : { name: finalName, label_forward: "A→B", label_backward: "B→A" });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onMouseDown={onCancel}>
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby="name-region-title"
        className="card w-full max-w-sm space-y-4 p-5 shadow-xl"
        onMouseDown={(e) => e.stopPropagation()}
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
        onKeyDown={(e) => e.key === "Escape" && onCancel()}
      >
        <div className="flex items-center gap-2">
          <span className="h-4 w-4 rounded" style={{ background: color }} />
          <h2 id="name-region-title" className="font-semibold">
            {kind === "polygon" ? "Name this road / area" : "Name this counting line"}
          </h2>
        </div>
        <label className="block space-y-1">
          <span className="label">Name</span>
          <input
            ref={inputRef}
            className="input"
            placeholder={defaultName}
            value={name}
            maxLength={200}
            onChange={(e) => setName(e.target.value)}
          />
          {duplicate && <span className="text-xs text-red-600">“{finalName}” is already used — choose another name.</span>}
          {kind === "polygon" && !duplicate && (
            <span className="text-xs text-ink-3">e.g. “A40 inbound”, “High Street”, “Car park exit”</span>
          )}
        </label>
        {kind === "line" && (
          <fieldset className="space-y-2">
            <legend className="label">Direction</legend>
            <label className="flex items-start gap-2 text-sm">
              <input type="radio" className="mt-1" checked={mode === "auto"} onChange={() => {
                setMode("auto");
                setFwd((v) => (v === "A→B" ? "In" : v));
                setBwd((v) => (v === "B→A" ? "Out" : v));
              }} />
              <span>Automatic: from the vehicle’s front or rear
                <span className="block text-xs text-ink-3">Vehicles coming towards the camera (front visible) vs going away</span>
              </span>
            </label>
            <label className="flex items-start gap-2 text-sm">
              <input type="radio" className="mt-1" checked={mode === "sides"} onChange={() => {
                setMode("sides");
                setFwd((v) => (v === "In" ? "A→B" : v));
                setBwd((v) => (v === "Out" ? "B→A" : v));
              }} />
              <span>By the side of the line crossed to
                <span className="block text-xs text-ink-3">For cameras looking across the road from the side</span>
              </span>
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className="label">{mode === "auto" ? "Towards the camera" : "Arrow direction"}</span>
                <input className="input" value={fwd} onChange={(e) => setFwd(e.target.value)} />
              </label>
              <label className="space-y-1">
                <span className="label">{mode === "auto" ? "Away from the camera" : "Opposite"}</span>
                <input className="input" value={bwd} onChange={(e) => setBwd(e.target.value)} />
              </label>
            </div>
          </fieldset>
        )}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn" onClick={onCancel}>Discard</button>
          <button type="submit" className="btn btn-primary" disabled={duplicate}>Save</button>
        </div>
      </form>
    </div>
  );
}
