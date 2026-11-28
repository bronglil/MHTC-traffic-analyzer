"""Prepare a vehicle-crop dataset for training, without fooling ourselves.

Input: a folder per class of vehicle crops, e.g. from ``app.tools.export_crops`` after a
person has sorted them::

    labelled/car/site1_t12_f000450.jpg
    labelled/lgv2/...
    labelled/ogv2/...

Folder names may be our class keys or any alias (``Articulated truck``, ``work van``...),
so a MIO-TCD style dataset maps straight onto the UK classes.

What makes the evaluation honest and the model better:

* **Grouped split.** Crops of the *same vehicle* (and, when there are enough videos,
  of the same video/site) never end up on both sides of the train/validation/test
  split. Splitting crop by crop leaks near-identical images into the test set and
  overstates accuracy; and domain shift between sites is the main source of error in
  surveillance vehicle classification (Silva et al., "A Benchmark for Vehicle
  Attribute Classification in Cross-Domain Surveillance Scenarios", 2026,
  arXiv:2609.01584), so whole held-out videos measure what matters.
* **Class balancing by effective number of samples** (Cui et al., "Class-Balanced
  Loss Based on Effective Number of Samples", CVPR 2019, arXiv:1901.05555):
  E_n = (1 - beta^n) / (1 - beta); class weight proportional to 1 / E_n. Coaches and
  articulated HGVs are rare next to cars; their training images are repeated in
  proportion to these weights.
* **Survey-condition augmentation.** Extra training copies at night (dark, low
  contrast, sensor noise), with motion blur, at low resolution and with heavy JPEG
  compression, which is what roadside survey cameras produce.
"""

from __future__ import annotations

import json
import random
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from app.vehicles import ALL_VEHICLE_TYPES, UNSPLIT_HGV, UNSPLIT_VAN, to_vehicle_type

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
# export_crops names crops "<video>_t<track>_f<frame>.jpg"
CROP_NAME = re.compile(r"^(?P<video>.+)_t(?P<track>\d+)_f(?P<frame>\d+)$")
# Hold out whole videos once there are this many; otherwise whole vehicles (tracks).
MIN_VIDEOS_FOR_VIDEO_SPLIT = 5


@dataclass(frozen=True)
class Sample:
    path: Path
    label: str
    video: str
    vehicle: str  # one physical vehicle: all its crops stay on one side of the split


def class_for_folder(name: str, classes: list[str]) -> str | None:
    """Our class key for a folder name, or None if it is not a vehicle class we train."""
    key = name.strip().lower()
    if key in classes:
        return key
    t = to_vehicle_type(name)
    # An unsplit van/HGV is ambiguous: it can't teach LGV1 vs LGV2 or OGV1 vs OGV2.
    return t if t in classes and t not in (UNSPLIT_VAN, UNSPLIT_HGV) else None


def scan(root: Path, classes: list[str] | None = None) -> tuple[list[Sample], list[str]]:
    """Samples under root/<class>/..., and the folders that were skipped."""
    classes = classes or ALL_VEHICLE_TYPES
    samples, skipped = [], []
    for folder in sorted(p for p in Path(root).iterdir() if p.is_dir() and not p.name.startswith(("_", "."))):
        label = class_for_folder(folder.name, classes)
        if label is None:
            skipped.append(folder.name)
            continue
        for f in sorted(folder.rglob("*")):
            if f.suffix.lower() not in IMAGE_EXT:
                continue
            m = CROP_NAME.match(f.stem)
            video = m.group("video") if m else f.parent.name
            vehicle = f"{m.group('video')}#{m.group('track')}" if m else f"{f.parent}/{f.stem}"
            samples.append(Sample(f, label, video, vehicle))
    return samples, skipped


def grouped_split(samples: list[Sample], fractions=(0.7, 0.15, 0.15), seed: int = 0
                  ) -> tuple[dict[str, str], str]:
    """Assign every group (video, or vehicle when there are few videos) to train / val /
    test so each class gets about the requested share in each part. Returns
    {group: part} and the grouping used ("video" or "vehicle")."""
    videos = {s.video for s in samples}
    by = "video" if len(videos) >= MIN_VIDEOS_FOR_VIDEO_SPLIT else "vehicle"
    key = (lambda s: s.video) if by == "video" else (lambda s: s.vehicle)
    groups: dict[str, Counter] = defaultdict(Counter)
    for s in samples:
        groups[key(s)][s.label] += 1
    totals = Counter(s.label for s in samples)
    names = ["train", "val", "test"]
    filled = {n: Counter() for n in names}
    rng = random.Random(seed)
    order = list(groups)
    rng.shuffle(order)
    # Largest groups first, each to the part that is furthest below its target for the
    # group's main classes (a greedy stratified group split).
    order.sort(key=lambda g: -sum(groups[g].values()))
    assign: dict[str, str] = {}
    for g in order:
        counts = groups[g]

        def deficit(part: str) -> float:
            share = fractions[names.index(part)]
            return sum(n * (share - filled[part][c] / max(1, totals[c])) for c, n in counts.items())

        part = max(names, key=deficit)
        assign[g] = part
        filled[part].update(counts)
    return {g: assign[g] for g in groups}, by


def effective_number_weights(counts: dict[str, int], beta: float = 0.999) -> dict[str, float]:
    """Cui et al. 2019: weight_c proportional to (1 - beta) / (1 - beta^n_c), normalised so the
    weights average 1 over classes."""
    raw = {c: (1 - beta) / (1 - beta ** n) for c, n in counts.items() if n > 0}
    mean = sum(raw.values()) / len(raw)
    return {c: w / mean for c, w in raw.items()}


def repeat_factors(counts: dict[str, int], beta: float = 0.999, cap: int = 8) -> dict[str, int]:
    """How many times to repeat each training image of a class: the class-balanced loss
    weights every sample of class c by weight_c, which resampling reproduces by repeating
    it weight_c / min(weight) times. Capped, to avoid memorising a handful of rare images."""
    w = effective_number_weights(counts, beta)
    low = min(w.values())
    return {c: max(1, min(cap, round(w[c] / low))) for c in w}


# ------------------------------------------------------------------ augmentation
def degrade(img: np.ndarray, kind: str, rng: random.Random) -> np.ndarray:
    """One survey-camera degradation of a crop."""
    if kind == "night":
        out = img.astype(np.float32) / 255.0
        out = np.power(out, rng.uniform(1.8, 2.8)) * rng.uniform(0.5, 0.8)  # dark, low contrast
        out[..., 0] *= rng.uniform(1.0, 1.15)  # slightly blue (BGR) street-lit look
        out += np.random.default_rng(rng.randrange(1 << 30)).normal(0, 0.03, out.shape)  # sensor noise
        return np.clip(out * 255, 0, 255).astype(np.uint8)
    if kind == "blur":
        k = rng.choice([5, 7, 9, 11])
        kernel = np.zeros((k, k), np.float32)
        if rng.random() < 0.5:
            kernel[k // 2, :] = 1.0 / k  # horizontal motion
        else:
            kernel[:, k // 2] = 1.0 / k
        return cv2.filter2D(img, -1, kernel)
    if kind == "lowres":
        h, w = img.shape[:2]
        f = rng.uniform(0.2, 0.45)
        small = cv2.resize(img, (max(4, int(w * f)), max(4, int(h * f))), interpolation=cv2.INTER_AREA)
        return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    if kind == "jpeg":
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, rng.randint(15, 35)])
        return cv2.imdecode(buf, cv2.IMREAD_COLOR) if ok else img
    raise ValueError(kind)


DEGRADATIONS = ("night", "blur", "lowres", "jpeg")


def build(root: Path, out: Path, classes: list[str] | None = None, fractions=(0.7, 0.15, 0.15),
          beta: float = 0.999, augment_fraction: float = 0.3, seed: int = 0) -> dict:
    """Write out/{train,val,test}/<class>/ (the layout YOLO classification training reads)
    and out/manifest.json. Only the training part is balanced and augmented: validation and
    test keep the real class mix so their numbers mean what they say."""
    samples, skipped = scan(root, classes)
    if not samples:
        raise ValueError(f"No labelled images found under {root} (expected {root}/<class>/*.jpg)")
    assign, by = grouped_split(samples, fractions, seed)
    key = (lambda s: s.video) if by == "video" else (lambda s: s.vehicle)
    if out.exists():
        shutil.rmtree(out)
    rng = random.Random(seed)
    parts: dict[str, list[Sample]] = defaultdict(list)
    for s in samples:
        parts[assign[key(s)]].append(s)
    train_counts = Counter(s.label for s in parts["train"])
    repeats = repeat_factors(dict(train_counts), beta) if train_counts else {}
    written: dict[str, Counter] = {p: Counter() for p in ("train", "val", "test")}
    for part, items in parts.items():
        for s in items:
            d = out / part / s.label
            d.mkdir(parents=True, exist_ok=True)
            stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{s.video}__{s.path.stem}")
            img = cv2.imread(str(s.path))
            if img is None:
                continue
            cv2.imwrite(str(d / f"{stem}.jpg"), img)
            written[part][s.label] += 1
            if part != "train":
                continue
            for r in range(1, repeats.get(s.label, 1)):  # class-balanced repeats, each degraded
                cv2.imwrite(str(d / f"{stem}__rep{r}.jpg"), degrade(img, rng.choice(DEGRADATIONS), rng))
                written[part][s.label] += 1
            if rng.random() < augment_fraction:
                kind = rng.choice(DEGRADATIONS)
                cv2.imwrite(str(d / f"{stem}__{kind}.jpg"), degrade(img, kind, rng))
                written[part][s.label] += 1
    for part in ("train", "val", "test"):  # every part needs every class folder
        for c in sorted(train_counts):
            (out / part / c).mkdir(parents=True, exist_ok=True)
    manifest = {
        "source": str(root), "split_by": by, "fractions": list(fractions), "skipped_folders": skipped,
        "labelled_images": dict(Counter(s.label for s in samples)),
        "groups": {p: sum(1 for g in assign.values() if g == p) for p in ("train", "val", "test")},
        "images_written": {p: dict(c) for p, c in written.items()},
        "class_repeats": repeats, "beta": beta, "augment_fraction": augment_fraction,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest
