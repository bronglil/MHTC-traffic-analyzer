"""Number plate reading (ANPR) for counted vehicles, with UK plate rules.

Reading uses ``fast-alpr`` (MIT): a YOLOv9 licence-plate detector and a compact
transformer OCR model, both ONNX on CPU, downloaded on first use. Each vehicle is read
on its few largest, fully visible views (closest to the camera, where the plate is
biggest); the readings are checked against UK registration formats, common OCR
confusions (O/0, I/1, S/5, B/8, Z/2, G/6) are corrected where the format makes the
character position unambiguous, and the views vote, weighted by the OCR's confidence.

UK plates also tell front from rear: front plates are white, rear plates yellow. The
plate colour is reported so it can confirm the motion-based front/rear decision.

Number plates are personal data (UK GDPR). ``mode="hashed"`` stores only a salted hash,
which still matches the same vehicle across videos/sites (journey times, origin-
destination) without keeping the registration itself.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass

import cv2
import numpy as np

# UK registration formats (DVLA): current (2001-), prefix (1983-2001), suffix (1963-83),
# dateless and Northern Ireland.
UK_FORMATS = [
    ("current", re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z]{3}$"), "LLDDLLL"),
    ("prefix", re.compile(r"^[A-Z][0-9]{1,3}[A-Z]{3}$"), None),
    ("suffix", re.compile(r"^[A-Z]{3}[0-9]{1,3}[A-Z]$"), None),
    ("northern_ireland", re.compile(r"^[A-Z]{3}[0-9]{1,4}$"), None),
    ("dateless", re.compile(r"^([A-Z]{1,3}[0-9]{1,4}|[0-9]{1,4}[A-Z]{1,3})$"), None),
]
TO_LETTER = {"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z", "6": "G", "4": "A", "7": "T"}
TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2", "G": "6", "A": "4", "T": "7"}


def uk_format(text: str) -> str | None:
    for name, rx, _ in UK_FORMATS:
        if rx.match(text):
            return name
    return None


def normalise_uk(raw: str) -> tuple[str, str | None]:
    """(plate, format): upper-case alphanumerics; a 7-character reading is coerced to the
    current format (2 letters, 2 digits, 3 letters) when that fixes look-alike characters."""
    text = re.sub(r"[^A-Z0-9]", "", raw.upper())
    fmt = uk_format(text)
    if fmt or len(text) != 7:
        return text, fmt
    pattern = UK_FORMATS[0][2]
    fixed = "".join(
        (TO_LETTER.get(c, c) if p == "L" else TO_DIGIT.get(c, c)) for c, p in zip(text, pattern, strict=True)
    )
    return (fixed, "current") if UK_FORMATS[0][1].match(fixed) else (text, None)


def plate_colour(crop: np.ndarray) -> str | None:
    """"yellow" (UK rear plate) or "white" (front) from the plate's background pixels."""
    if crop.size == 0:
        return None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    v = hsv[..., 2]
    bright = hsv[v >= np.percentile(v, 60)]  # the background, not the black characters
    if len(bright) == 0:
        return None
    h, s = float(np.median(bright[:, 0])), float(np.median(bright[:, 1]))
    # Measured on real UK plates: yellow hue 20-26 with saturation 43 (in shade) to 134;
    # white saturation ~20 (slightly blue in daylight).
    if 12 <= h <= 40 and s >= 35:
        return "yellow"
    if s < 30:
        return "white"
    return None


@dataclass
class PlateResult:
    text: str  # registration, or "#<hash>" in hashed mode
    confidence: float
    uk_format: str | None
    colour: str | None  # yellow (rear) / white (front)


class PlateReader:
    """Collects each vehicle's best views while it is tracked and reads its plate once
    it is counted."""

    def __init__(self, mode: str = "on", views: int = 3, min_width: int = 60, salt: str = "",
                 reader=None) -> None:
        if mode not in ("on", "hashed"):
            raise ValueError("mode must be 'on' or 'hashed'")
        self.mode, self.views, self.min_width, self.salt = mode, views, min_width, salt
        self._reader = reader  # callable(image) -> [(text, confidence, (x1, y1, x2, y2))]
        self._crops: dict[int, list[tuple[float, np.ndarray]]] = defaultdict(list)
        self._last_seen: dict[int, int] = {}

    def _read(self, image: np.ndarray):
        if self._reader is None:
            from fast_alpr import ALPR

            alpr = ALPR(detector_model="yolo-v9-t-640-license-plate-end2end", ocr_model="cct-s-v2-global-model",
                        ocr_device="cpu")

            def reader(img):
                out = []
                for r in alpr.predict(img):
                    if not r.ocr or not r.ocr.text:
                        continue
                    conf = r.ocr.confidence
                    conf = float(np.mean(conf)) if isinstance(conf, list | tuple) else float(conf)
                    b = r.detection.bounding_box
                    out.append((r.ocr.text, conf, (int(b.x1), int(b.y1), int(b.x2), int(b.y2))))
                return out

            self._reader = reader
        return self._reader(image)

    def observe(self, track_id: int, frame_index: int, image: np.ndarray, box: tuple[float, float, float, float]) -> None:
        """Keep the vehicle's ``views`` largest fully visible crops (plates are biggest there)."""
        h, w = image.shape[:2]
        x1, y1, x2, y2 = box
        if x2 - x1 < self.min_width or x1 <= 2 or y1 <= 2 or x2 >= w - 2 or y2 >= h - 2:
            return
        self._last_seen[track_id] = frame_index
        area = (x2 - x1) * (y2 - y1)
        keep = self._crops[track_id]
        if len(keep) >= self.views and area <= keep[-1][0]:
            return
        pad_x, pad_y = 0.05 * (x2 - x1), 0.05 * (y2 - y1)
        crop = image[int(max(0, y1 - pad_y)):int(min(h, y2 + pad_y)), int(max(0, x1 - pad_x)):int(min(w, x2 + pad_x))].copy()
        keep.append((area, crop))
        keep.sort(key=lambda e: -e[0])
        del keep[self.views:]

    def read(self, track_id: int) -> tuple[PlateResult | None, np.ndarray | None]:
        """Vote over the vehicle's kept views; frees them. Also returns the vehicle's best
        full-resolution view, for a person to read the plate when the machine can't."""
        crops = self._crops.pop(track_id, [])
        best_view = crops[0][1] if crops else None
        self._last_seen.pop(track_id, None)
        readings: list[tuple[str, str | None, float, str | None]] = []  # text, format, conf, colour
        for _, crop in crops:
            found = self._read(crop)
            # A box can take in part of a neighbouring vehicle: keep the plate nearest the
            # middle of the vehicle's view.
            cw = crop.shape[1]
            found = sorted(found, key=lambda r: abs((r[2][0] + r[2][2]) / 2 - cw / 2))[:1]
            for raw, conf, (px1, py1, px2, py2) in found:
                text, fmt = normalise_uk(raw)
                if len(text) >= 2:
                    readings.append((text, fmt, conf, plate_colour(crop[max(0, py1):py2, max(0, px1):px2])))
        if not readings:
            return None, best_view
        # Readings in a UK format outweigh others; among the group with the most weight
        # (same length), each character position is voted on (temporal fusion).
        groups: dict[int, list] = defaultdict(list)
        for r in readings:
            groups[len(r[0])].append(r)
        weight = lambda r: r[2] * (1.0 if r[1] else 0.4)  # noqa: E731
        group = max(groups.values(), key=lambda g: sum(weight(r) for r in g))
        chars, agreement = [], []
        for i in range(len(group[0][0])):
            tally: dict[str, float] = defaultdict(float)
            for r in group:
                tally[r[0][i]] += weight(r)
            c = max(tally, key=tally.get)
            chars.append(c)
            agreement.append(tally[c] / sum(tally.values()))
        best, fmt = normalise_uk("".join(chars))
        mean_conf = sum(r[2] for r in group) / len(group)
        confidence = mean_conf * sum(agreement) / len(agreement)
        colours = [r[3] for r in group if r[3]]
        colour = max(set(colours), key=colours.count) if colours else None
        text = best if self.mode == "on" else "#" + hashlib.sha256((self.salt + best).encode()).hexdigest()[:12]
        return PlateResult(text, round(min(1.0, confidence), 3), fmt, colour), best_view

    def forget_older_than(self, frame_index: int, frames: int) -> None:
        """Drop views of tracks gone for a while that were never counted (bounded memory)."""
        for tid in [t for t, f in self._last_seen.items() if frame_index - f > frames]:
            self._crops.pop(tid, None)
            self._last_seen.pop(tid, None)
