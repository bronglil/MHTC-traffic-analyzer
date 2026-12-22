/** UK survey classes (DfT vehicle definitions; LGV1/LGV2 and OGV1/OGV2 survey splits). */
export const VEHICLE_TYPES = ["car", "lgv1", "lgv2", "ogv1", "ogv2", "bus", "motorcycle", "bicycle"] as const;

export const VEHICLE_LABELS: Record<string, string> = {
  car: "Car",
  lgv1: "LGV1",
  lgv2: "LGV2",
  ogv1: "OGV1",
  ogv2: "OGV2",
  bus: "Bus / Coach",
  motorcycle: "Motorcycle (MCL)",
  bicycle: "Pedal cycle (PCL)",
  truck: "HGV (unsplit)", // analyses made before the OGV1/OGV2 split
};

/** Short UK survey codes for tight spaces (same as the video overlay and backend SHORT_LABELS). */
export const SHORT_LABELS: Record<string, string> = {
  car: "Car", lgv1: "LGV1", lgv2: "LGV2", ogv1: "OGV1", ogv2: "OGV2", bus: "PSV", motorcycle: "MCL", bicycle: "PCL",
  truck: "HGV",
};

/** A count's vehicle types in catalogue order, e.g. "Car 3, LGV1 1, MCL 2". */
export function typesText(byType: Record<string, number>): string {
  const order = [...VEHICLE_TYPES, "truck"] as string[];
  return Object.entries(byType)
    .filter(([, n]) => n > 0)
    .sort(([a], [b]) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99))
    .map(([t, n]) => `${SHORT_LABELS[t] ?? t} ${n}`)
    .join(", ");
}

export const VEHICLE_HINTS: Record<string, string> = {
  car: "Cars and taxis: nine or fewer seats, incl. SUVs; a car towing a caravan counts once",
  lgv1: "Small car-derived vans and pickups, up to 3.5 t (e.g. Transit Connect, Caddy, Berlingo)",
  lgv2: "Larger vans up to 3.5 t (e.g. Transit, Sprinter, Crafter, Luton)",
  ogv1: "Rigid goods vehicles over 3.5 t with 2 or 3 axles",
  ogv2: "Rigid goods vehicles with 4+ axles and all articulated lorries",
  bus: "Buses and coaches (PSV over 3.5 t)",
  motorcycle: "Motorcycles, scooters and mopeds",
  bicycle: "Pedal cycles, incl. electric bicycles",
};

// Fixed colour slot per type: adding OGV2 kept every earlier type's colour (OGV1 = old HGV).
const COLOR_SLOT: Record<string, number> = {
  car: 1, lgv1: 2, lgv2: 3, ogv1: 4, truck: 4, bus: 5, motorcycle: 6, bicycle: 7, ogv2: 8,
};

/** Colour follows the vehicle type (fixed slot), never its rank in a chart. */
export function vehicleColor(type: string): string {
  const slot = COLOR_SLOT[type];
  return slot ? `var(--series-${slot})` : "var(--text-muted)";
}

export const DIRECTION_ORDER = ["N", "NE", "E", "SE", "S", "SW", "W", "NW", "stationary"];

export function directionLabel(d: string): string {
  const names: Record<string, string> = {
    N: "↑ N", NE: "↗ NE", E: "→ E", SE: "↘ SE", S: "↓ S", SW: "↙ SW", W: "← W", NW: "↖ NW", stationary: "• Stationary",
  };
  return names[d] ?? d;
}

/** Distinct colours for user-drawn roads/areas/lines — same list and order as backend app/colors.py. */
export const REGION_COLORS = ["#f59e0b", "#06b6d4", "#a855f7", "#84cc16", "#ec4899", "#3b82f6", "#ef4444", "#14b8a6"];
export const WHOLE_FRAME_COLOR = "#9ca3af";
export function regionColor(index: number): string {
  return REGION_COLORS[index % REGION_COLORS.length];
}

/** Types shown in results: the current classes plus legacy ones that older analyses stored. */
export const DISPLAY_TYPES: readonly string[] = [...VEHICLE_TYPES, "truck"];
