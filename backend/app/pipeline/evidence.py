"""Per-vehicle evidence for reports: a photo of every counted vehicle and, optionally, its
number plate (see anpr.py).

While a vehicle is tracked its best (largest, fully visible) view is kept; when the
analyzer counts it, the photo is saved as ``<dir>/<track>.jpg`` and its plate is read.
Only tracks still in view, or counted, hold images, so memory stays bounded on long videos.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from app.pipeline.anpr import PlateReader

PHOTO_WIDTH = 320
# A plate read below this confidence, or not in a UK format, is left for a person to read.
MANUAL_BELOW = 0.8


class VehicleEvidence:
    def __init__(self, photo_dir: str | None = None, plates: PlateReader | None = None, forget_after: int = 300) -> None:
        self.dir = Path(photo_dir) if photo_dir else None
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)
        self.plates = plates
        self.forget_after = forget_after
        self._best: dict[int, tuple[float, np.ndarray]] = {}
        self._last_seen: dict[int, int] = {}
        self._done: dict[int, object] = {}  # track -> PlateResult | None, once handled
        self._seen_records = 0

    @property
    def active(self) -> bool:
        return bool(self.dir or self.plates)

    def observe(self, frame_index: int, image: np.ndarray, tracks: list[tuple[int, tuple[float, float, float, float]]]) -> None:
        h, w = image.shape[:2]
        for tid, (x1, y1, x2, y2) in tracks:
            if self.plates:
                self.plates.observe(tid, frame_index, image, (x1, y1, x2, y2))
            if not self.dir:
                continue
            self._last_seen[tid] = frame_index
            edge = x1 <= 2 or y1 <= 2 or x2 >= w - 2 or y2 >= h - 2
            score = (x2 - x1) * (y2 - y1) * (0.3 if edge else 1.0)
            if score <= self._best.get(tid, (0.0,))[0]:
                continue
            px, py = 0.08 * (x2 - x1), 0.08 * (y2 - y1)
            crop = image[int(max(0, y1 - py)):int(min(h, y2 + py)), int(max(0, x1 - px)):int(min(w, x2 + px))]
            if crop.size == 0:
                continue
            if crop.shape[1] > PHOTO_WIDTH:
                crop = cv2.resize(crop, (PHOTO_WIDTH, max(1, int(crop.shape[0] * PHOTO_WIDTH / crop.shape[1]))),
                                  interpolation=cv2.INTER_AREA)
            self._best[tid] = (score, crop.copy())
        if frame_index % 50 == 0:
            for tid in [t for t, f in self._last_seen.items() if frame_index - f > self.forget_after
                        and t not in self._done]:
                self._best.pop(tid, None)
                self._last_seen.pop(tid, None)
            if self.plates:
                self.plates.forget_older_than(frame_index, self.forget_after)

    def attach(self, records: list) -> None:
        """Give newly counted records (ZoneCount / LineCrossing) their photo and plate."""
        for rec in records:
            tid = rec.track_id
            if tid not in self._done:
                result, view = self.plates.read(tid) if self.plates else (None, None)
                if self.dir and tid in self._best:
                    cv2.imwrite(str(self.dir / f"{tid}.jpg"), self._best.pop(tid)[1], [cv2.IMWRITE_JPEG_QUALITY, 85])
                status = None
                if self.plates:
                    ok = result is not None and result.confidence >= MANUAL_BELOW and result.uk_format is not None
                    status = "read" if ok else "manual"
                    if not ok and view is not None and self.dir:
                        # Full resolution, high quality: for a person to read the plate.
                        cv2.imwrite(str(self.dir / f"{tid}_hq.jpg"), view, [cv2.IMWRITE_JPEG_QUALITY, 95])
                self._done[tid] = (result, status)
            result, status = self._done[tid]
            rec.plate_status = status
            if result is not None:
                rec.plate, rec.plate_confidence, rec.plate_colour = result.text, result.confidence, result.colour
                # UK plates: yellow = rear, white = front. Fills in front/rear when motion couldn't tell.
                if rec.facing is None and result.colour in ("yellow", "white"):
                    rec.facing = "rear" if result.colour == "yellow" else "front"
