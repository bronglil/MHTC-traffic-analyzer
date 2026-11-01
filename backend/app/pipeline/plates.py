"""Number plate recognition (ANPR) stage — optional, runs after tracking and classification.

For every tracked vehicle the stage crops the vehicle from the **full-resolution** frame
(not the detector's downscaled input) and asks a plate reader for plates in that crop.
Reads are collected over the whole track and combined by a confidence-weighted vote, so one
blurred frame cannot decide the plate.

Each counted vehicle ends up with one of these statuses:

``read``    a plate was read consistently and confidently;
``review``  something was read but not confidently (or not in a valid UK format);
``missed``  no plate could be read at all.

For every counted vehicle the stage keeps a **snapshot** (the largest view of the vehicle)
and, when a plate was found, a crop of the plate, so a person can check ``review`` / ``missed``
vehicles and type the plate in by hand.

Front or rear, towards or away
------------------------------
Two independent clues say which end of a vehicle the camera saw and which way it was going:

* **Plate colour** (UK plates only): front plates are white, rear plates are yellow.
* **Movement**: a vehicle whose box grows (or moves down the picture) is coming towards the
  camera; one that shrinks (or moves up) is going away.

Normally the front is seen when a vehicle comes towards the camera. When the two clues disagree
(the rear plate is seen while the vehicle comes towards the camera, or the front while it goes
away) the vehicle is **reversing**. Whether "towards the camera" means entering or leaving the
site is a per-camera setting (``towards_camera``).
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np

from app.pipeline.types import TrackedObject

log = logging.getLogger("traffic_vision.plates")

PLATE_STATUSES = ("read", "review", "missed")

# ------------------------------------------------------------------ plate text
# UK formats, compact (no spaces). See https://www.gov.uk/displaying-number-plates
UK_PATTERNS = (
    re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z]{3}$"),  # current (2001-):  AB12 CDE
    re.compile(r"^[A-Z][0-9]{1,3}[A-Z]{3}$"),  # prefix (1983-2001): A123 BCD
    re.compile(r"^[A-Z]{3}[0-9]{1,3}[A-Z]$"),  # suffix (1963-1983): ABC 123D
    re.compile(r"^[0-9]{1,4}[A-Z]{1,3}$"),  # dateless: 1234 AB
    re.compile(r"^[A-Z]{1,3}[0-9]{1,4}$"),  # dateless: ABC 1234
)
_TO_LETTER = str.maketrans({"0": "O", "1": "I", "2": "Z", "4": "A", "5": "S", "6": "G", "8": "B"})
_TO_DIGIT = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "A": "4", "S": "5",
                           "G": "6", "B": "8"})
MAX_PLATE_LENGTH = 10


def compact(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def is_uk_plate(text: str) -> bool:
    return any(p.match(text) for p in UK_PATTERNS)


def normalise_plate(text: str, plate_format: str = "uk") -> tuple[str, bool] | None:
    """Clean OCR text. Returns ``(plate, valid_format)`` or None when nothing usable is left.

    For UK plates a read that is not a valid format but becomes the current format
    (AB12CDE) after swapping look-alike characters (0/O, 1/I, 5/S, 8/B ...) is corrected.
    """
    t = compact(text)
    if not 2 <= len(t) <= MAX_PLATE_LENGTH:
        return None
    if plate_format != "uk":
        return t, True
    if is_uk_plate(t):
        return t, True
    if len(t) == 7:
        fixed = t[:2].translate(_TO_LETTER) + t[2:4].translate(_TO_DIGIT) + t[4:].translate(_TO_LETTER)
        if UK_PATTERNS[0].match(fixed):
            return fixed, True
    return t, False


def format_plate(text: str | None) -> str | None:
    """Display form: the current UK format gets its usual space (AB12 CDE)."""
    if not text:
        return text
    return f"{text[:4]} {text[4:]}" if UK_PATTERNS[0].match(text) else text


# ------------------------------------------------------------- front / rear
def plate_view(plate_bgr: np.ndarray) -> str | None:
    """UK plate colour: yellow background = rear plate, white = front plate. None if unclear."""
    if plate_bgr is None or plate_bgr.size == 0 or min(plate_bgr.shape[:2]) < 4:
        return None
    hsv = cv2.cvtColor(plate_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0].astype(int), hsv[..., 1].astype(int), hsv[..., 2].astype(int)
    bright = v > 90  # the plate background, not the black characters
    n = int(bright.sum())
    if n < 0.2 * h.size:
        return None
    yellow = float((bright & (h >= 12) & (h <= 40) & (s >= 70)).sum()) / n
    white = float((bright & (s < 50)).sum()) / n
    if yellow >= 0.3:
        return "rear"
    if white >= 0.5 and yellow < 0.1:
        return "front"
    return None


# ------------------------------------------------------------------ readers
@dataclass(slots=True)
class PlateHit:
    text: str
    confidence: float
    box: tuple[int, int, int, int]  # plate box inside the image given to the reader


class PlateReader(Protocol):
    def read(self, image: np.ndarray) -> list[PlateHit]: ...


class FastAlprReader:
    """Plate detector + OCR from the ``fast-alpr`` package (ONNX, runs on CPU).

    The models are downloaded on first use and cached (see the Dockerfile, which bakes them in).
    """

    def __init__(self, detector_model: str = "yolo-v9-t-384-license-plate-end2end",
                 ocr_model: str = "cct-xs-v2-global-model", detector_conf: float = 0.3) -> None:
        try:
            from fast_alpr import ALPR
        except ImportError as exc:  # pragma: no cover - depends on the install
            raise RuntimeError("Number plate recognition needs the 'fast-alpr' package: "
                               "pip install 'fast-alpr[onnx]'") from exc
        self.alpr = ALPR(detector_model=detector_model, detector_conf_thresh=detector_conf, ocr_model=ocr_model,
                         ocr_device="cpu")

    def read(self, image: np.ndarray) -> list[PlateHit]:
        hits = []
        for r in self.alpr.predict(image):
            if r.ocr is None or not r.ocr.text:
                continue
            conf = r.ocr.confidence
            conf = float(np.mean(conf)) if isinstance(conf, list | tuple | np.ndarray) else float(conf or 0.0)
            b = r.detection.bounding_box
            hits.append(PlateHit(r.ocr.text, conf, (int(b.x1), int(b.y1), int(b.x2), int(b.y2))))
        return hits


# -------------------------------------------------------------------- stage
@dataclass
class _PlateTrack:
    seen: int = 0
    votes: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    valid: dict[str, bool] = field(default_factory=dict)
    reads: int = 0
    attempts: int = 0
    best_plate_conf: float = 0.0
    view_votes: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    best_area: float = 0.0
    snapshot_at_border: bool = True
    first_box: tuple[float, float, float, float] | None = None
    last_box: tuple[float, float, float, float] | None = None
    first_time: float = 0.0
    last_time: float = 0.0
    settled: bool = False


class PlateRecognizer:
    """Collects plate reads and snapshots per track (see module docstring)."""

    def __init__(
        self,
        reader: PlateReader,
        out_dir: Path | str,
        frame_size: tuple[int, int],
        plate_format: str = "uk",
        min_confidence: float = 0.6,
        towards_camera: str = "in",  # "in" | "out": what coming towards the camera means for the site
        sample_every: int = 2,
        min_vehicle_width: int = 80,
        enough_reads: int = 6,
        max_attempts: int = 60,
    ) -> None:
        self.reader = reader
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.w, self.h = frame_size
        self.plate_format = plate_format
        self.min_confidence = min_confidence
        self.towards_camera = towards_camera
        self.sample_every = max(1, sample_every)
        self.min_vehicle_width = min_vehicle_width
        self.enough_reads = enough_reads
        self.max_attempts = max_attempts
        self._tracks: dict[int, _PlateTrack] = {}

    # ............................................................ per frame
    def _clamp(self, obj: TrackedObject, pad: float = 0.0) -> tuple[int, int, int, int]:
        bw, bh = obj.x2 - obj.x1, obj.y2 - obj.y1
        x1 = int(max(0, obj.x1 - pad * bw))
        y1 = int(max(0, obj.y1 - pad * bh))
        x2 = int(min(self.w, obj.x2 + pad * bw))
        y2 = int(min(self.h, obj.y2 + pad * bh))
        return x1, y1, x2, y2

    def _at_border(self, obj: TrackedObject) -> bool:
        m = 2
        return obj.x1 <= m or obj.y1 <= m or obj.x2 >= self.w - m or obj.y2 >= self.h - m

    def observe(self, timestamp: float, objects: Iterable[TrackedObject], image: np.ndarray,
                canonical: Callable[[int], int] = lambda t: t) -> None:
        for obj in objects:
            tid = canonical(obj.track_id)
            st = self._tracks.get(tid)
            if st is None:
                st = self._tracks[tid] = _PlateTrack(first_time=timestamp)
            st.seen += 1
            box = (obj.x1, obj.y1, obj.x2, obj.y2)
            st.first_box = st.first_box or box
            st.last_box, st.last_time = box, timestamp

            x1, y1, x2, y2 = self._clamp(obj)
            if x2 - x1 < 4 or y2 - y1 < 4:
                continue
            area = float((x2 - x1) * (y2 - y1))
            border = self._at_border(obj)
            # Best snapshot: the largest view, preferring one fully inside the picture.
            if (st.snapshot_at_border and not border) or (
                    area > st.best_area * 1.2 and (not border or st.snapshot_at_border)):
                px1, py1, px2, py2 = self._clamp(obj, pad=0.1)
                self._write(f"{tid}.jpg", image[py1:py2, px1:px2], max_width=800)
                st.best_area, st.snapshot_at_border = area, border

            # Narrower vehicles have plates too small to read; and a vehicle tried many times
            # without any result (dirty, hidden plate) is left for the person checking the pictures.
            if (st.settled or (st.seen - 1) % self.sample_every or x2 - x1 < self.min_vehicle_width
                    or (st.attempts >= self.max_attempts and not st.reads)):
                continue
            crop = image[y1:y2, x1:x2]
            st.attempts += 1
            try:
                hits = self.reader.read(crop)
            except Exception:  # noqa: BLE001 - one bad crop must not stop the analysis
                log.exception("Plate reader failed on track %s", tid)
                continue
            if not hits:
                continue
            hit = max(hits, key=lambda h: h.confidence)  # another vehicle's plate can be in the crop too
            norm = normalise_plate(hit.text, self.plate_format)
            if norm is None:
                continue
            text, valid = norm
            st.votes[text] += hit.confidence
            st.counts[text] += 1
            st.valid[text] = st.valid.get(text, False) or valid
            st.reads += 1
            bx1, by1, bx2, by2 = hit.box
            plate_img = crop[max(0, by1):max(0, by2), max(0, bx1):max(0, bx2)]
            if self.plate_format == "uk":
                view = plate_view(plate_img)
                if view:
                    st.view_votes[view] += hit.confidence
            if hit.confidence > st.best_plate_conf and plate_img.size:
                st.best_plate_conf = hit.confidence
                self._write(f"{tid}_plate.jpg", plate_img, min_width=240)
            top = max(st.counts, key=lambda t: st.votes[t])
            if st.counts[top] >= self.enough_reads and st.counts[top] >= 0.8 * st.reads:
                st.settled = True  # enough agreeing reads: stop spending time on this vehicle

    def _write(self, name: str, img: np.ndarray, max_width: int | None = None, min_width: int | None = None) -> None:
        if img is None or img.size == 0:
            return
        h, w = img.shape[:2]
        if max_width and w > max_width:
            img = cv2.resize(img, (max_width, max(1, int(h * max_width / w))), interpolation=cv2.INTER_AREA)
        elif min_width and w < min_width:
            img = cv2.resize(img, (min_width, max(1, int(h * min_width / w))), interpolation=cv2.INTER_CUBIC)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if ok:
            (self.out_dir / name).write_bytes(buf.tobytes())

    # ............................................................ results
    def _movement(self, st: _PlateTrack) -> str | None:
        """towards | away (from the camera) | None when the vehicle barely moved."""
        if st.first_box is None or st.last_box is None:
            return None
        h0 = st.first_box[3] - st.first_box[1]
        h1 = st.last_box[3] - st.last_box[1]
        if h0 > 0 and h1 > 0:
            ratio = h1 / h0
            if ratio >= 1.15:
                return "towards"
            if ratio <= 1 / 1.15:
                return "away"
        dy = st.last_box[3] - st.first_box[3]  # base moving down the picture = coming closer
        if abs(dy) >= 0.05 * self.h:
            return "towards" if dy > 0 else "away"
        return None

    def result(self, track_id: int) -> dict[str, Any]:
        st = self._tracks.get(track_id) or _PlateTrack()
        plate, confidence, valid, status = None, 0.0, False, "missed"
        candidates = []
        if st.votes:
            total = sum(st.votes.values())
            ranked = sorted(st.votes, key=lambda t: st.votes[t], reverse=True)
            plate = ranked[0]
            valid = st.valid.get(plate, False)
            agreement = st.votes[plate] / total
            mean_conf = st.votes[plate] / st.counts[plate]
            confidence = round(agreement * mean_conf, 3)
            confident = confidence >= self.min_confidence and (st.counts[plate] >= 2 or confidence >= 0.9)
            status = "read" if confident and valid else "review"
            candidates = [{"plate": t, "reads": st.counts[t], "score": round(st.votes[t] / total, 3)}
                          for t in ranked[:3]]

        view = None
        if st.view_votes:
            best = max(st.view_votes, key=st.view_votes.get)
            if st.view_votes[best] >= 0.65 * sum(st.view_votes.values()):
                view = best
        movement = self._movement(st)
        if view is None and movement is not None:
            view = "front" if movement == "towards" else "rear"  # assume driving forwards
            view_source = "movement"
        else:
            view_source = "plate colour" if view else None
        reversing = bool(view and movement and view_source == "plate colour"
                         and (view == "rear") == (movement == "towards"))
        heading = movement or ({"front": "towards", "rear": "away"}.get(view) if view else None)
        site = None
        if heading:
            site = self.towards_camera if heading == "towards" else ("out" if self.towards_camera == "in" else "in")
        return {
            "plate": plate,
            "confidence": confidence,
            "status": status,
            "valid_format": valid,
            "reads": st.reads,
            "attempts": st.attempts,
            "candidates": candidates,
            "view": view,
            "view_source": view_source,
            "movement": movement,
            "reversing": reversing,
            "site_direction": site,
            "has_snapshot": (self.out_dir / f"{track_id}.jpg").exists(),
            "has_plate_image": (self.out_dir / f"{track_id}_plate.jpg").exists(),
        }

    def finalize(self, zone_counts: Sequence[Mapping[str, Any]], line_crossings: Sequence[Mapping[str, Any]] = (),
                 movements: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
        """One plate record per counted vehicle; images of vehicles that were not counted are removed."""
        vehicles: dict[int, dict[str, Any]] = {}

        def add(tid: int, vtype: str, t0: float, t1: float, where: str) -> None:
            v = vehicles.setdefault(tid, {"track_id": tid, "vehicle_type": vtype, "first_time": t0,
                                          "last_time": t1, "areas": []})
            v["first_time"], v["last_time"] = min(v["first_time"], t0), max(v["last_time"], t1)
            if where not in v["areas"]:
                v["areas"].append(where)

        for z in zone_counts:
            add(z["track_id"], z["vehicle_type"], z["first_time"], z["last_time"], z["zone_name"])
        for c in line_crossings:
            add(c["track_id"], c["vehicle_type"], c["time"], c["time"], c["line_name"])
        for m in movements:
            add(m["track_id"], m["vehicle_type"], m["start_time"], m["end_time"], f"{m['from_name']} → {m['to_name']}")

        for f in self.out_dir.glob("*.jpg"):
            tid = f.stem.removesuffix("_plate")
            if not tid.isdigit() or int(tid) not in vehicles:
                f.unlink(missing_ok=True)
        rows = []
        for tid in sorted(vehicles, key=lambda t: vehicles[t]["first_time"]):
            rows.append({**vehicles[tid], **self.result(tid)})
        return rows


def plate_summary(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts by status (a manual entry counts as 'manual') and by site direction."""
    by_status: dict[str, int] = defaultdict(int)
    by_site: dict[str, int] = defaultdict(int)
    total = reversing = 0
    for r in rows:
        total += 1
        by_status["manual" if r.get("manual_plate") else r["status"]] += 1
        by_site[r.get("site_direction") or "unknown"] += 1
        reversing += bool(r.get("reversing"))
    return {"total": total, "by_status": dict(by_status), "by_site_direction": dict(by_site), "reversing": reversing}
