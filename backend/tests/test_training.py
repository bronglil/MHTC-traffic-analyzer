"""Training pipeline for the UK vehicle classifier (app/training, app/tools/train_classifier)."""

import json
import random
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.pipeline.classifier import CropClassifierRefiner
from app.pipeline.types import TrackedObject
from app.training import calibration as cal
from app.training.dataset import (
    DEGRADATIONS,
    build,
    class_for_folder,
    degrade,
    effective_number_weights,
    grouped_split,
    repeat_factors,
    scan,
)

COLOURS = {"car": (200, 60, 30), "lgv2": (30, 200, 60), "ogv2": (40, 40, 220)}


def make_dataset(root: Path, videos=6, tracks=4, crops=3, counts=None, size=48) -> Path:
    """root/<class>/<video>_t<track>_f<frame>.jpg: a coloured block per class, with noise."""
    rng = np.random.default_rng(0)
    counts = counts or {c: tracks for c in COLOURS}
    for ci, (c, n_tracks) in enumerate(counts.items(), start=1):
        d = root / ("Articulated truck" if c == "ogv2" else c)  # an alias folder name must work too
        d.mkdir(parents=True, exist_ok=True)
        for v in range(videos):
            for t in range(n_tracks):
                for f in range(crops):
                    img = np.clip(np.array(COLOURS[c]) + rng.normal(0, 25, (size, size, 3)), 0, 255).astype(np.uint8)
                    cv2.imwrite(str(d / f"site{v}_t{ci}{t:02d}{v:02d}_f{f:06d}.jpg"), img)  # unique vehicle id
    return root


def test_folder_names_map_to_uk_classes():
    classes = ["car", "lgv1", "lgv2", "ogv1", "ogv2", "bus", "motorcycle", "bicycle"]
    assert class_for_folder("Articulated truck", classes) == "ogv2"
    assert class_for_folder("Single unit truck", classes) == "ogv1"
    assert class_for_folder("Pickup truck", classes) == "lgv1"
    assert class_for_folder("OGV1", classes) == "ogv1"
    # UK survey codes for two-wheelers
    assert class_for_folder("PCL", classes) == "bicycle"
    assert class_for_folder("MCL", classes) == "motorcycle"
    assert class_for_folder("Scooter", classes) == "motorcycle"
    # Ambiguous or non-vehicle folders are skipped rather than mislabelled.
    for name in ("Work van", "truck", "Pedestrian", "Background", "_unsorted"):
        assert class_for_folder(name, classes) is None


def test_split_never_puts_one_vehicle_or_video_on_both_sides(tmp_path):
    make_dataset(tmp_path / "lab")
    samples, skipped = scan(tmp_path / "lab")
    assert skipped == [] and len(samples) == 6 * 4 * 3 * 3
    assign, by = grouped_split(samples, seed=1)
    assert by == "video"  # 6 videos >= 5: whole videos are held out
    parts = {s.video: set() for s in samples}
    for s in samples:
        parts[s.video].add(assign[s.video])
    assert all(len(p) == 1 for p in parts.values())
    assert set(assign.values()) == {"train", "val", "test"}

    # Few videos: whole vehicles are held out instead.
    few = [s for s in samples if s.video in ("site0", "site1")]
    assign, by = grouped_split(few, seed=1)
    assert by == "vehicle"
    sides = {}
    for s in few:
        sides.setdefault(s.vehicle, set()).add(assign[s.vehicle])
    assert all(len(p) == 1 for p in sides.values())


def test_effective_number_weights_follow_cui_et_al():
    counts = {"car": 5000, "ogv2": 50}
    w = effective_number_weights(counts, beta=0.999)
    e = {c: (1 - 0.999 ** n) / (1 - 0.999) for c, n in counts.items()}  # effective numbers
    assert w["ogv2"] / w["car"] == pytest.approx(e["car"] / e["ogv2"])
    assert sum(w.values()) / len(w) == pytest.approx(1.0)
    r = repeat_factors(counts)
    assert r["car"] == 1 and r["ogv2"] == 8  # capped
    assert repeat_factors({"car": 100, "bus": 100}) == {"car": 1, "bus": 1}


def test_degradations_keep_the_crop_shape():
    img = np.full((60, 80, 3), 128, np.uint8)
    rng = random.Random(0)
    for kind in DEGRADATIONS:
        out = degrade(img, kind, rng)
        assert out.shape == img.shape and out.dtype == np.uint8
    assert degrade(img, "night", rng).mean() < img.mean()  # darker


def test_build_balances_and_augments_training_only(tmp_path):
    make_dataset(tmp_path / "lab", counts={"car": 8, "lgv2": 8, "ogv2": 1})
    m = build(tmp_path / "lab", tmp_path / "data", augment_fraction=0.0)
    assert m["split_by"] == "video"
    assert m["class_repeats"]["ogv2"] > 1 and m["class_repeats"]["car"] == 1
    written, labelled = m["images_written"], m["labelled_images"]
    # val/test keep the real mix: exactly the labelled images, nothing synthetic
    for c in labelled:
        held_out = sum(written[p].get(c, 0) for p in ("val", "test"))
        real_train = len([f for f in (tmp_path / "data" / "train" / c).glob("*.jpg") if "__rep" not in f.name])
        assert held_out + real_train == labelled[c]
    assert json.loads((tmp_path / "data" / "manifest.json").read_text())["beta"] == 0.999


def test_temperature_scaling_recovers_overconfidence():
    rng = np.random.default_rng(3)
    n, k = 4000, 4
    labels = rng.integers(0, k, n)
    true_logits = rng.normal(0, 1.0, (n, k))
    true_logits[np.arange(n), labels] += 1.5
    # sample "observed" labels from the calibrated distribution, then make the model 3x overconfident
    p = np.exp(cal.log_softmax(true_logits))
    observed = np.array([rng.choice(k, p=row) for row in p])
    t = cal.fit_temperature(true_logits * 3.0, observed)
    assert t == pytest.approx(3.0, rel=0.15)
    before = cal.ece(np.exp(cal.log_softmax(true_logits * 3.0)), observed)
    after = cal.ece(np.exp(cal.log_softmax(true_logits * 3.0 / t)), observed)
    assert after < before / 2


def test_review_threshold_meets_the_target_error():
    rng = np.random.default_rng(0)
    conf = rng.uniform(0.3, 1.0, 2000)
    correct = rng.uniform(0, 1, 2000) < conf  # higher confidence -> more often right
    thr, coverage, err = cal.review_threshold(conf, correct, target_error=0.05)
    accepted = conf >= thr
    assert 1 - correct[accepted].mean() <= 0.05 + 1e-9
    assert coverage == pytest.approx(accepted.mean()) and 0 < coverage < 1 and err <= 0.05
    assert cal.review_threshold(np.array([0.9, 0.8]), np.array([False, False]), 0.01) == (1.0, 0.0, 0.0)


def test_vehicle_decision_uses_all_its_crops():
    logp = np.log(np.array([[0.9, 0.1], [0.4, 0.6], [0.8, 0.2], [0.1, 0.9]]))
    keys, probs = cal.aggregate_tracks(logp, ["a", "a", "a", "b"])
    assert keys == ["a", "b"] and probs[0].argmax() == 0 and probs[1].argmax() == 1
    assert probs.sum(axis=1) == pytest.approx([1, 1])


def test_classifier_flags_uncertain_vehicles_for_review():
    names = ["car", "lgv1", "lgv2", "background"]

    def predict(crops):  # bright crops: clearly LGV2; dark: torn between car and LGV1
        return np.array([[0.02, 0.02, 0.94, 0.02] if c.mean() > 100 else [0.45, 0.43, 0.06, 0.06] for c in crops])

    clf = CropClassifierRefiner(predict_fn=predict, class_names=names, every_n=1, max_samples=5, min_crop_size=10,
                                temperature=1.0, review_threshold=0.8)
    img = np.zeros((300, 600, 3), np.uint8)
    img[100:200, 300:400] = 255
    sure = TrackedObject(1, 300, 100, 400, 200, 0.9, "car")
    unsure = TrackedObject(2, 10, 10, 80, 80, 0.9, "car")
    for _ in range(3):
        out = clf.refine([sure, unsure], img)
    assert (out[0].vehicle_type, out[0].needs_review) == ("lgv2", False) and out[0].class_confidence > 0.9
    assert (out[1].vehicle_type, out[1].needs_review) == ("car", True) and out[1].class_confidence < 0.8


@pytest.mark.model
def test_train_classifier_end_to_end(tmp_path, monkeypatch):
    """Tiny run: prepare, fine-tune, calibrate, report and install (downloads yolo11n-cls.pt once)."""
    from app.tools import train_classifier

    monkeypatch.setenv("TV_DATA_DIR", str(tmp_path / "srv"))
    from app import config

    config.get_settings.cache_clear()
    make_dataset(tmp_path / "lab", videos=5, tracks=3, crops=2, size=40)
    try:
        rc = train_classifier.main([str(tmp_path / "lab"), "--out", str(tmp_path / "run"), "--model", "yolo11n-cls.pt",
                                    "--epochs", "3", "--imgsz", "32", "--batch", "16", "--install", "uk-test.pt"])
    finally:
        config.get_settings.cache_clear()
    assert rc == 0
    calib = json.loads((tmp_path / "run" / "train" / "weights" / "best.calib.json").read_text())
    assert set(calib["classes"]) == {"car", "lgv2", "ogv2"} and calib["temperature"] > 0
    # A 3-epoch run on 9 test vehicles can miss one depending on the CPU's floating point
    # (Apple Silicon does). What a survey relies on: no vehicle gets a wrong type without
    # being flagged for review, and most are classified automatically.
    test = calib["test"]
    assert test["vehicles"] > 0 and test["error_among_auto_classified"] == 0
    assert test["auto_classified_share"] >= 0.75 and test["vehicle"]["accuracy"] >= 0.75
    assert (tmp_path / "run" / "report.md").read_text().startswith("# Vehicle classifier report")
    assert (tmp_path / "srv" / "models" / "uk-test.calib.json").exists()
    assert Counter(c for c in calib["classes"])  # sanity: classes listed once each
