"""Vehicle type catalogue (UK survey classes) and detector-class mapping.

Classes follow the Department for Transport vehicle definitions used in road
traffic counts (https://roadtraffic.dft.gov.uk/about, "Vehicle definitions"),
with the usual survey splits of light vans (LGV1/LGV2) and heavy goods
vehicles (OGV1/OGV2):

* ``car`` - cars and taxis: passenger vehicles with nine or fewer seats, incl.
  SUVs and three-wheeled cars; a car towing a caravan or trailer is one vehicle.
* ``lgv1`` / ``lgv2`` - light goods vehicles, <= 3.5 t gross weight (DfT "light
  vans": car-based vans, transit-type vans, pickups, ambulances). LGV1 = small,
  car-derived vans and pickups (VW Caddy, Ford Transit Connect, Citroen Berlingo);
  LGV2 = larger panel / Luton / dropside vans up to 3.5 t (Ford Transit,
  Mercedes Sprinter, VW Crafter, Renault Master).
* ``ogv1`` - rigid heavy goods vehicles (> 3.5 t) with two or three axles.
* ``ogv2`` - rigid HGVs with four or more axles and all articulated HGVs (and
  rigid HGVs drawing trailers). DfT counts these by axles on the road: raised
  "sleeping" axles do not count.
* ``bus`` - buses and coaches (public service vehicles > 3.5 t, PSV).
* ``motorcycle`` - motorcycles, scooters and mopeds (incl. combinations).
* ``bicycle`` - pedal cycles, including electric bicycles.

Intermediate classes, resolved by the classification stage: ``van`` (an LGV not
yet split into LGV1/LGV2) and ``hgv`` (a goods vehicle over 3.5 t not yet split
into OGV1/OGV2; COCO's "truck"). ``truck`` is kept only so analyses made before
the OGV split still display.
"""

from __future__ import annotations

from enum import Enum


class VehicleType(str, Enum):
    CAR = "car"
    LGV1 = "lgv1"
    LGV2 = "lgv2"
    OGV1 = "ogv1"
    OGV2 = "ogv2"
    BUS = "bus"
    MOTORCYCLE = "motorcycle"
    BICYCLE = "bicycle"


ALL_VEHICLE_TYPES: list[str] = [v.value for v in VehicleType]

VEHICLE_LABELS: dict[str, str] = {
    "car": "Car",
    "lgv1": "LGV1 (small van)",
    "lgv2": "LGV2 (large van)",
    "ogv1": "OGV1 (rigid HGV, 2-3 axles)",
    "ogv2": "OGV2 (artic / 4+ axle HGV)",
    "bus": "Bus / Coach (PSV)",
    "motorcycle": "Motorcycle (MCL)",
    "bicycle": "Pedal cycle (PCL)",
    # analyses made before the OGV1/OGV2 split
    "truck": "HGV (unsplit)",
}

# Intermediate classes: a van whose LGV1/LGV2 split, or an HGV whose OGV1/OGV2
# split, is still to be decided by the classification stage.
UNSPLIT_VAN = "van"
UNSPLIT_HGV = "hgv"

# Detector / classifier class name (lower-cased, spaces/underscores ignored)
# -> canonical type (or the unsplit "van").
CLASS_NAME_ALIASES: dict[str, str] = {
    "car": "car",
    "taxi": "car",
    "suv": "car",
    # DfT counts pickups as light vans; small enough to sit with car-derived vans.
    "pickup": "lgv1",
    "pickuptruck": "lgv1",
    "van": UNSPLIT_VAN,
    "lgv": UNSPLIT_VAN,
    "lgv1": "lgv1",
    "smallvan": "lgv1",
    "cardrivenvan": "lgv1",
    "cardrivedvan": "lgv1",
    "minivan": "lgv1",
    "lgv2": "lgv2",
    "largevan": "lgv2",
    "panelvan": "lgv2",
    "lutonvan": "lgv2",
    "workvan": UNSPLIT_VAN,
    "truck": UNSPLIT_HGV,
    "lorry": UNSPLIT_HGV,
    "hgv": UNSPLIT_HGV,
    "ogv": UNSPLIT_HGV,
    "ogv1": "ogv1",
    "rigid": "ogv1",
    "rigidhgv": "ogv1",
    "singleunittruck": "ogv1",
    "ogv2": "ogv2",
    "articulated": "ogv2",
    "articulatedtruck": "ogv2",
    "artic": "ogv2",
    "bus": "bus",
    "coach": "bus",
    "psv": "bus",
    "motorcycle": "motorcycle",
    "motorbike": "motorcycle",
    "mc": "motorcycle",
    "mcl": "motorcycle",  # UK survey code
    "scooter": "motorcycle",
    "moped": "motorcycle",
    "bicycle": "bicycle",
    "bike": "bicycle",
    "pedalcycle": "bicycle",
    "pc": "bicycle",
    "pcl": "bicycle",  # UK survey code
    "cycle": "bicycle",
}


def to_vehicle_type(class_name: str) -> str | None:
    key = class_name.strip().lower().replace(" ", "").replace("_", "").replace("-", "")
    return CLASS_NAME_ALIASES.get(key)


# Short UK survey codes, for places with little room (video overlay, one-line summaries).
SHORT_LABELS: dict[str, str] = {
    "car": "Car", "lgv1": "LGV1", "lgv2": "LGV2", "ogv1": "OGV1", "ogv2": "OGV2", "bus": "PSV",
    "motorcycle": "MCL", "bicycle": "PCL", "truck": "HGV", "hgv": "HGV", "van": "Van",
}


def types_text(by_type, sep: str = ", ") -> str:
    """Vehicle types of a count in report order, e.g. "Car 3, LGV1 1, MCL 2"."""
    order = {t: i for i, t in enumerate(ALL_VEHICLE_TYPES)}
    items = sorted(((t, n) for t, n in by_type.items() if n), key=lambda kv: (order.get(kv[0], 99), kv[0]))
    return sep.join(f"{SHORT_LABELS.get(t, t)} {n}" for t, n in items)


def direction_types_text(by_direction_type, by_direction=None) -> str:
    """Directions with their vehicle types, e.g. "In 2 (Car 1, LGV1 1), Out 1 (Car 1)".
    Falls back to plain direction totals for analyses saved without the per-type split."""
    if by_direction_type:
        parts = sorted(by_direction_type.items(), key=lambda kv: -sum(kv[1].values()))
        return ", ".join(f"{d} {sum(bt.values())} ({types_text(bt)})" for d, bt in parts)
    return ", ".join(f"{d} {n}" for d, n in sorted((by_direction or {}).items(), key=lambda kv: -kv[1]))


def report_types(*by_type_maps) -> list[str]:
    """Columns for a report: the current classes, plus any other type found in the data
    (e.g. ``truck`` in analyses made before the OGV1/OGV2 split)."""
    seen = {t for m in by_type_maps for t, n in m.items() if n}
    return ALL_VEHICLE_TYPES + sorted(seen - set(ALL_VEHICLE_TYPES))


def upgrade_vehicle_types(types: list[str]) -> list[str]:
    """Selections saved before the OGV split: "truck" means both OGV classes."""
    if "truck" not in types:
        return list(types)
    return list(dict.fromkeys(t for x in types for t in (("ogv1", "ogv2") if x == "truck" else (x,))))
