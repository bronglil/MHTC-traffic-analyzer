"""Trustworthy confidences and a "needs review" threshold for vehicle classes.

* **Temperature scaling** (Guo et al., "On Calibration of Modern Neural Networks",
  ICML 2017, arXiv:1706.04599): modern networks are over-confident; dividing the
  logits by one temperature T fitted on held-out data (minimum negative log-likelihood)
  makes a "90 % sure" mean right about 90 % of the time. Measured with the expected
  calibration error (ECE).
* **Per-vehicle evidence.** A vehicle is seen in many frames; its class probabilities
  are the normalised geometric mean of its crops' calibrated probabilities (mean of
  log-probabilities), so one blurred frame can't flip it.
* **Selective classification / reject option** (Geifman & El-Yaniv, "Selective
  Classification for Deep Neural Networks", NeurIPS 2017, arXiv:1705.08500): choose
  the lowest confidence threshold at which the vehicles kept stay within a target
  error rate (e.g. 1 %) on held-out data. Vehicles below it are flagged for a person
  to check instead of silently getting a wrong class.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def log_softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=-1, keepdims=True)
    return z - np.log(np.exp(z).sum(axis=-1, keepdims=True))


def nll(logits: np.ndarray, labels: np.ndarray, t: float) -> float:
    return float(-log_softmax(logits / t)[np.arange(len(labels)), labels].mean())


def fit_temperature(logits: np.ndarray, labels: np.ndarray, lo: float = 0.05, hi: float = 20.0) -> float:
    """Temperature minimising held-out NLL (golden-section search on log T; NLL is unimodal in T)."""
    a, b = np.log(lo), np.log(hi)
    g = (np.sqrt(5) - 1) / 2
    c, d = b - g * (b - a), a + g * (b - a)
    for _ in range(80):
        if nll(logits, labels, np.exp(c)) < nll(logits, labels, np.exp(d)):
            b = d
        else:
            a = c
        c, d = b - g * (b - a), a + g * (b - a)
    return float(np.exp((a + b) / 2))


def ece(probs: np.ndarray, labels: np.ndarray, bins: int = 15) -> float:
    """Expected calibration error: |accuracy - confidence| averaged over confidence bins."""
    conf = probs.max(axis=1)
    correct = probs.argmax(axis=1) == labels
    edges = np.linspace(0, 1, bins + 1)
    total = 0.0
    for lo_, hi_ in zip(edges[:-1], edges[1:], strict=True):
        m = (conf > lo_) & (conf <= hi_)
        if m.any():
            total += m.mean() * abs(correct[m].mean() - conf[m].mean())
    return float(total)


def aggregate_tracks(log_probs: np.ndarray, groups: Sequence[str]) -> tuple[list[str], np.ndarray]:
    """Per-vehicle class probabilities: normalised geometric mean over the vehicle's crops."""
    order: dict[str, list[int]] = {}
    for i, g in enumerate(groups):
        order.setdefault(g, []).append(i)
    keys = list(order)
    out = np.stack([np.exp(log_softmax(log_probs[idx].mean(axis=0))) for idx in order.values()])
    return keys, out


def review_threshold(confidence: np.ndarray, correct: np.ndarray, target_error: float) -> tuple[float, float, float]:
    """Lowest confidence threshold whose accepted vehicles have an error rate <= target.

    Returns (threshold, coverage, error among accepted). Coverage is the share of vehicles
    classified automatically; the rest are flagged for review. With no threshold meeting the
    target, everything is flagged (threshold 1.0, coverage 0)."""
    order = np.argsort(-confidence)
    conf, ok = confidence[order], correct[order].astype(float)
    errors = np.cumsum(1 - ok)
    n = np.arange(1, len(ok) + 1)
    risk = errors / n
    best = -1
    for k in range(len(ok)):  # accept the k+1 most confident; ties must be accepted together
        if risk[k] <= target_error and (k == len(ok) - 1 or conf[k + 1] < conf[k]):
            best = k
    if best < 0:
        return 1.0, 0.0, 0.0
    return float(conf[best]), float((best + 1) / len(ok)), float(risk[best])


def confusion(pred: np.ndarray, labels: np.ndarray, n: int) -> np.ndarray:
    m = np.zeros((n, n), int)
    for p, t in zip(pred, labels, strict=True):
        m[t, p] += 1
    return m
