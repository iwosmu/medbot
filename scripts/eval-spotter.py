#!/usr/bin/env python3
"""How often does the spotter's detector find a person? Measured on E-FPDS or PST900.

PST900 (`--set pst900`) is our validation set: 885 pictures from a robot in
a coal mine and dark rooms, DARPA Subterranean Challenge, with a "survivor"
(a person or a warm dummy, lying or sitting) in 346 of them:
https://github.com/ShreyasSkandanS/pst900_thermal_rgb
Give the folder that holds train/ and test/. A survivor's box is made here
from the dataset's per-pixel labels (class 4). For it the columns are:
  survivor   part of the survivors that got a box (IoU of 0.5 or more)
  loose      the same with IoU of 0.3 or more: a box that is there but fits badly
  flagged    part of the pictures with a survivor that got any box at all
  false      boxes in the pictures with no survivor, for each 100 of them
The people who ran the robot are not labelled; one of them in a picture
counts as a false box.

    uv run --group spotter scripts/eval-spotter.py --set pst900 PATH/TO/PST900_RGBT_Dataset yolo26n.pt yolo26m.pt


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
LOOSE = 0.3
SURVIVOR = 4  # PST900's label for a survivor; 1 to 3 are a fire extinguisher, a backpack and a hand drill
SURVIVOR_MIN_PIXELS = 150  # a smaller patch is a speck of label, not a person to find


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


def survivors(label: Path) -> list[tuple[bool, tuple[float, float, float, float]]]:
    """The survivors in one PST900 picture, as boxes around the labelled pixels."""
    import cv2
    import numpy as np

    mask = (cv2.imread(str(label), cv2.IMREAD_UNCHANGED) == SURVIVOR).astype(np.uint8)
    if not mask.any():
        return []
    joined = cv2.dilate(mask, np.ones((15, 15), np.uint8))  # a label in pieces (a strap, a shadow across it) is one person
    n, parts = cv2.connectedComponents(joined)
    out = []
    for i in range(1, n):
        ys, xs = np.nonzero((parts == i) & (mask == 1))
        if len(xs) >= SURVIVOR_MIN_PIXELS:
            out.append((True, (float(xs.min()), float(ys.min()), float(xs.max() + 1), float(ys.max() + 1))))
    return out


def match(truth, found, conf: float, least: float = IOU):
    """Give each found box, surest first, to the labelled person it covers best. Returns (hit for each person, boxes on nobody)."""
    hit = [False] * len(truth)
    stray = 0
    for box, c in sorted(found, key=lambda f: -f[1]):
        if c < conf:
            continue
        best, best_iou = None, least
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
    p = argparse.ArgumentParser(description="Measure person detectors on the E-FPDS or the PST900 pictures.")
    p.add_argument("--set", choices=("efpds", "pst900"), default="efpds", help="which dataset `data` is (default efpds)")
    p.add_argument("--split", choices=("all", "train", "test"), default="all", help="pst900 only: which half to measure on; a detector trained by scripts/train-spotter.py must be measured on test")
    p.add_argument("data", type=Path, help="the folder with the pictures and their .txt files (searched with its subfolders)")
    p.add_argument("models", nargs="+", help="weights: names ultralytics knows, or files")
    p.add_argument("--size", type=int, default=640, help="the picture's longer side as the detector sees it")
    p.add_argument("--device", help="cpu, mps, cuda (default: the best one here)")
    a = p.parse_args()

    import torch
    from ultralytics import YOLO

    mine = a.set == "pst900"
    if mine:
        pictures = sorted(f for f in a.data.glob(("*" if a.split == "all" else a.split) + "/rgb/*.png") if (f.parents[1] / "labels" / f.name).exists())
        truth = [survivors(f.parents[1] / "labels" / f.name) for f in pictures]
    else:
        pictures = sorted(f for f in a.data.rglob("*.png") if f.with_suffix(".txt").exists())
        truth = [labels(f.with_suffix(".txt")) for f in pictures]
    if not pictures:
        sys.exit(f"no pictures with labels under {a.data}")
    fallen = sum(f for t in truth for f, _ in t)
    upright = sum(not f for t in truth for f, _ in t)
    with_fallen = sum(any(f for f, _ in t) for t in truth)
    device = a.device or ("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")
    empty = len(pictures) - with_fallen
    if mine:
        print(f"{len(pictures)} pictures, {fallen} survivors in {with_fallen} of them, {empty} pictures with none; {device}, size {a.size}")
        print(f"{'model':<26}{'conf':>6}{'survivor':>10}{'loose':>9}{'flagged':>9}{'false':>8}{'ms':>7}")
    else:
        print(f"{len(pictures)} pictures, {fallen} fallen people, {upright} upright, {with_fallen} pictures with a fallen person; {device}, size {a.size}, IoU {IOU}")
        print(f"{'model':<26}{'conf':>6}{'fallen':>9}{'upright':>9}{'flagged':>9}{'false':>8}{'ms':>7}")

    for name in a.models:
        path = Path(name)
        if not path.exists() and path.parent == Path("."):
            path = ROOT / ".tools" / name  # where the spotter keeps its models
        shown = path.name if path.name != "best.pt" else path.parents[1].name  # a trained one: its run's name
        model = YOLO(str(path))
        model.predict(str(pictures[0]), device=device, imgsz=a.size, verbose=False)  # the first one is slow: not timed
        found = []
        start = time.monotonic()
        for f in pictures:
            r = model.predict(str(f), classes=[0], conf=min(CONFS), imgsz=a.size, device=device, verbose=False)[0]
            found.append(list(zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist())))
        ms = (time.monotonic() - start) / len(pictures) * 1000
        for conf in CONFS:
            hit_f = hit_u = flagged = stray = loose = stray_empty = 0
            for t, d in zip(truth, found):
                hit, s = match(t, d, conf)
                stray += s
                if mine:
                    loose += sum(match(t, d, conf, LOOSE)[0])
                    stray_empty += 0 if t else s
                hit_f += sum(h for h, (f, _) in zip(hit, t) if f)
                hit_u += sum(h for h, (f, _) in zip(hit, t) if not f)
                flagged += any(f for f, _ in t) and any(c >= conf for _, c in d)
            if mine:
                print(
                    f"{shown[:25]:<26}{conf:>6.2f}{hit_f / fallen:>10.1%}{loose / fallen:>9.1%}{flagged / with_fallen:>9.1%}"
                    f"{stray_empty / empty * 100:>8.1f}{ms:>7.0f}"
                )
                continue
            print(
                f"{shown[:25]:<26}{conf:>6.2f}{hit_f / fallen:>9.1%}{hit_u / upright:>9.1%}{flagged / with_fallen:>9.1%}"
                f"{stray / len(pictures) * 100:>8.1f}{ms:>7.0f}"
            )


if __name__ == "__main__":
    main()
