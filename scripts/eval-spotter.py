#!/usr/bin/env python3
"""How often does the spotter's detector find a person? Measured on E-FPDS.

E-FPDS (Fallen Person Dataset, University of Alcala) has pictures taken by a
patrol robot, with a box around each person and whether they have fallen:
https://gram.web.uah.es/data/datasets/fpds/index.html
Download its test set and unpack it outside git. Each picture NAME.png has
NAME.txt with one line for each person: `fall left right top bottom`, in
pixels; fall is 1 for a fallen person and -1 for one who has not fallen.

    uv run --group spotter scripts/eval-spotter.py PATH/TO/test yolo26n.pt yolo26m.pt

For each model and each confidence it prints:
  fallen     part of the fallen people that got a box (IoU of 0.5 or more)
  upright    the same for the people who have not fallen
  flagged    part of the pictures with a fallen person that got any box at all:
             what the "person seen" light needs
  false      boxes on no labelled person, for each 100 pictures
  ms         time for one picture on this machine

The dataset asks that its test set is used for reporting only, not for
tuning. So: do not pick settings by these numbers and then report them.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFS = (0.25, 0.35, 0.5)
IOU = 0.5


def iou(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def labels(txt: Path) -> list[tuple[bool, tuple[float, float, float, float]]]:
    """The people in one picture: (fallen, (x1, y1, x2, y2))."""
    out = []
    for line in txt.read_text().split("\n"):
        if not line.strip():
            continue
        fall, left, right, top, bottom = (int(v) for v in line.split())
        out.append((fall == 1, (min(left, right), min(top, bottom), max(left, right), max(top, bottom))))
    return out


def match(truth, found, conf: float):
    """Give each found box, surest first, to the labelled person it covers best. Returns (hit for each person, boxes on nobody)."""
    hit = [False] * len(truth)
    stray = 0
    for box, c in sorted(found, key=lambda f: -f[1]):
        if c < conf:
            continue
        best, best_iou = None, IOU
        for i, (_, t) in enumerate(truth):
            v = iou(box, t)
            if not hit[i] and v >= best_iou:
                best, best_iou = i, v
        if best is None:
            stray += 1
        else:
            hit[best] = True
    return hit, stray


def main() -> None:
    p = argparse.ArgumentParser(description="Measure person detectors on the E-FPDS pictures.")
    p.add_argument("data", type=Path, help="the folder with the pictures and their .txt files (searched with its subfolders)")
    p.add_argument("models", nargs="+", help="weights: names ultralytics knows, or files")
    p.add_argument("--size", type=int, default=640, help="the picture's longer side as the detector sees it")
    p.add_argument("--device", help="cpu, mps, cuda (default: the best one here)")
    a = p.parse_args()

    import torch
    from ultralytics import YOLO

    pictures = sorted(f for f in a.data.rglob("*.png") if f.with_suffix(".txt").exists())
    if not pictures:
        sys.exit(f"no pictures with labels under {a.data}")
    truth = [labels(f.with_suffix(".txt")) for f in pictures]
    fallen = sum(f for t in truth for f, _ in t)
    upright = sum(not f for t in truth for f, _ in t)
    with_fallen = sum(any(f for f, _ in t) for t in truth)
    device = a.device or ("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")
    print(f"{len(pictures)} pictures, {fallen} fallen people, {upright} upright, {with_fallen} pictures with a fallen person; {device}, size {a.size}, IoU {IOU}")
    print(f"{'model':<14}{'conf':>6}{'fallen':>9}{'upright':>9}{'flagged':>9}{'false':>8}{'ms':>7}")

    for name in a.models:
        path = Path(name)
        if not path.exists() and path.parent == Path("."):
            path = ROOT / ".tools" / name  # where the spotter keeps its models
        model = YOLO(str(path))
        model.predict(str(pictures[0]), device=device, imgsz=a.size, verbose=False)  # the first one is slow: not timed
        found = []
        start = time.monotonic()
        for f in pictures:
            r = model.predict(str(f), classes=[0], conf=min(CONFS), imgsz=a.size, device=device, verbose=False)[0]
            found.append(list(zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist())))
        ms = (time.monotonic() - start) / len(pictures) * 1000
        for conf in CONFS:
            hit_f = hit_u = flagged = stray = 0
            for t, d in zip(truth, found):
                hit, s = match(t, d, conf)
                stray += s
                hit_f += sum(h for h, (f, _) in zip(hit, t) if f)
                hit_u += sum(h for h, (f, _) in zip(hit, t) if not f)
                flagged += any(f for f, _ in t) and any(c >= conf for _, c in d)
            print(
                f"{path.name:<14}{conf:>6.2f}{hit_f / fallen:>9.1%}{hit_u / upright:>9.1%}{flagged / with_fallen:>9.1%}"
                f"{stray / len(pictures) * 100:>8.1f}{ms:>7.0f}"
            )


if __name__ == "__main__":
    main()
