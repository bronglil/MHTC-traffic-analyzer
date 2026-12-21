"""Train a UK vehicle-type classifier on your own labelled survey crops.

    python -m app.tools.train_classifier labelled/ --out runs/uk-classes

``labelled/`` holds one folder per class (car, lgv1, lgv2, ogv1, ogv2, bus, motorcycle,
bicycle; aliases such as "Articulated truck" also work), usually filled by sorting the
output of ``python -m app.tools.export_crops`` (and by corrections made in the app).

Steps (see app/training/ for the research behind each):

1. Grouped train / validation / test split: whole videos (or whole vehicles) are held
   out, so the test numbers reflect new footage rather than near-copies of training images.
2. Class balancing by effective number of samples and survey-condition augmentation
   (night, motion blur, low resolution, heavy JPEG) of the training part only.
3. Fine-tune a YOLO classification model (ImageNet-pretrained) at 224 px.
4. Temperature scaling on the validation part: calibrated confidences.
5. Per-vehicle decisions (geometric mean over each vehicle's crops) and a review
   threshold so that vehicles above it stay within ``--target-error`` on validation;
   the rest are flagged "needs review" in the app.
6. A report on the held-out test part: accuracy, per-class precision / recall,
   confusion matrix, calibration error, and how many vehicles would be flagged.

The model and its ``<name>.calib.json`` are copied to the models directory with
``--install NAME``; choose "Custom classification model" and enter NAME in the app.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import numpy as np

from app.training import calibration as cal
from app.training.dataset import CROP_NAME, build
from app.vehicles import ALL_VEHICLE_TYPES, VEHICLE_LABELS


def _vehicle_of(path: Path) -> str:
    """Vehicle id from a dataset file name "<video>__<original stem>[__aug].jpg"."""
    parts = path.stem.split("__")
    original = parts[1] if len(parts) > 1 else parts[0]
    m = CROP_NAME.match(original)
    return f"{m.group('video')}#{m.group('track')}" if m else f"{path.parent.name}/{original}"


def predict_logits(model, files: list[Path], batch: int = 64) -> np.ndarray:
    """Log-probabilities from the classification model, in the model's class order."""
    out = []
    for i in range(0, len(files), batch):
        res = model.predict([str(f) for f in files[i:i + batch]], verbose=False)
        out += [np.log(np.clip(r.probs.data.cpu().numpy(), 1e-9, 1.0)) for r in res]
    return np.stack(out) if out else np.zeros((0, len(model.names)))


def evaluate(model, split_dir: Path, classes: list[str]):
    files, labels = [], []
    for c in classes:
        for f in sorted((split_dir / c).glob("*.jpg")):
            files.append(f)
            labels.append(classes.index(c))
    return files, np.array(labels, int), predict_logits(model, files)


def summarise(classes, labels, probs) -> dict:
    pred = probs.argmax(axis=1)
    m = cal.confusion(pred, labels, len(classes))
    per_class = {}
    for i, c in enumerate(classes):
        tp, support, predicted = m[i, i], m[i].sum(), m[:, i].sum()
        per_class[c] = {"support": int(support), "recall": round(tp / support, 4) if support else None,
                        "precision": round(tp / predicted, 4) if predicted else None}
    return {"accuracy": round(float((pred == labels).mean()), 4) if len(labels) else None,
            "per_class": per_class, "confusion": m.tolist()}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("labelled", type=Path, help="folder with one sub-folder of crops per class")
    p.add_argument("--out", type=Path, default=Path("runs/uk-classes"))
    p.add_argument("--model", default="yolo11s-cls.pt", help="starting weights (ImageNet-pretrained YOLO classifier)")
    p.add_argument("--epochs", type=int, default=40)
    p.add_argument("--imgsz", type=int, default=224)
    p.add_argument("--batch", type=int, default=32)
    p.add_argument("--target-error", type=float, default=0.01,
                   help="max error rate among vehicles classified automatically (rest: needs review)")
    p.add_argument("--beta", type=float, default=0.999, help="class-balancing beta (Cui et al. 2019)")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--device", default=None)
    p.add_argument("--install", metavar="NAME", help="copy the model to the models directory as NAME (e.g. uk-cls.pt)")
    args = p.parse_args(argv)

    from ultralytics import YOLO

    data = args.out / "data"
    manifest = build(args.labelled, data, beta=args.beta, seed=args.seed)
    print(json.dumps({k: manifest[k] for k in ("split_by", "labelled_images", "groups", "class_repeats")}, indent=2))
    present = [c for c in ALL_VEHICLE_TYPES if manifest["labelled_images"].get(c)]
    for part in ("val", "test"):
        empty = [c for c in present if not any((data / part / c).glob("*.jpg"))]
        if empty:
            print(f"warning: no {part} images for {', '.join(empty)} - label more videos of these classes",
                  file=sys.stderr)

    # A last batch of one image gives BatchNorm a single value per channel (Ultralytics
    # refuses that at small image sizes): use a batch one larger instead.
    batch = args.batch
    if batch > 0 and sum(1 for _ in (data / "train").rglob("*.jpg")) % batch == 1:
        batch += 1
    YOLO(args.model).train(data=str(data), epochs=args.epochs, imgsz=args.imgsz, batch=batch,
                           project=str(args.out.resolve()), name="train", exist_ok=True, seed=args.seed,
                           device=args.device, plots=False, verbose=False)
    best = args.out / "train" / "weights" / "best.pt"
    model = YOLO(str(best))
    names = [model.names[i] for i in sorted(model.names)]

    # Calibrate on validation, report on test.
    v_files, v_labels, v_logits = evaluate(model, data / "val", names)
    t_files, t_labels, t_logits = evaluate(model, data / "test", names)
    temperature = cal.fit_temperature(v_logits, v_labels) if len(v_labels) else 1.0
    v_vehicles = [_vehicle_of(f) for f in v_files]
    v_keys, v_probs = cal.aggregate_tracks(cal.log_softmax(v_logits / temperature), v_vehicles)
    v_label_of = dict(zip(v_vehicles, v_labels, strict=True))
    v_truth = np.array([v_label_of[k] for k in v_keys], int)
    threshold, v_cov, v_risk = cal.review_threshold(v_probs.max(axis=1), v_probs.argmax(axis=1) == v_truth,
                                                    args.target_error)

    t_vehicles = [_vehicle_of(f) for f in t_files]
    t_keys, t_probs = cal.aggregate_tracks(cal.log_softmax(t_logits / temperature), t_vehicles)
    t_label_of = dict(zip(t_vehicles, t_labels, strict=True))
    t_truth = np.array([t_label_of[k] for k in t_keys], int)
    t_conf = t_probs.max(axis=1)
    accepted = t_conf >= threshold
    t_correct = t_probs.argmax(axis=1) == t_truth
    report = {
        "classes": names,
        "temperature": round(temperature, 4),
        "review_threshold": round(threshold, 4),
        "target_error": args.target_error,
        "validation": {"vehicles": len(v_keys), "coverage": round(v_cov, 4), "error_accepted": round(v_risk, 4)},
        "test": {
            "vehicles": len(t_keys),
            "crops": len(t_files),
            "crop_ece_before": round(cal.ece(np.exp(cal.log_softmax(t_logits)), t_labels), 4) if len(t_files) else None,
            "crop_ece_after": round(cal.ece(np.exp(cal.log_softmax(t_logits / temperature)), t_labels), 4)
            if len(t_files) else None,
            "vehicle": summarise(names, t_truth, t_probs),
            "auto_classified_share": round(float(accepted.mean()), 4) if len(t_keys) else None,
            "error_among_auto_classified": round(float(1 - t_correct[accepted].mean()), 4) if accepted.any() else None,
            "flagged_for_review": int((~accepted).sum()),
        },
        "dataset": manifest,
    }
    calib = best.with_suffix(".calib.json")
    calib.write_text(json.dumps(report, indent=2))
    lines = [f"# Vehicle classifier report ({args.out})", "",
             f"Test vehicles: {len(t_keys)} (held out by {manifest['split_by']}).", "",
             f"- Accuracy (all vehicles): {report['test']['vehicle']['accuracy']}",
             f"- Classified automatically: {report['test']['auto_classified_share']} of vehicles, error among them "
             f"{report['test']['error_among_auto_classified']} (target {args.target_error})",
             f"- Flagged for review: {report['test']['flagged_for_review']}",
             f"- Calibration error (ECE) before / after temperature {temperature:.2f}: "
             f"{report['test']['crop_ece_before']} / {report['test']['crop_ece_after']}", "",
             "| Class | Test vehicles | Recall | Precision |", "|---|---|---|---|"]
    for c in names:
        pc = report["test"]["vehicle"]["per_class"][c]
        lines.append(f"| {VEHICLE_LABELS.get(c, c)} | {pc['support']} | {pc['recall']} | {pc['precision']} |")
    (args.out / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    if args.install:
        from app.config import get_settings

        dest = get_settings().models_dir / args.install
        shutil.copy(best, dest)
        shutil.copy(calib, dest.with_suffix(".calib.json"))
        print(f"Installed {dest} (+ calibration). Choose 'Custom classification model' = {args.install}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
