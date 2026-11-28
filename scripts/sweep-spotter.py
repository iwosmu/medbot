#!/usr/bin/env python3
"""PST900 in more detail: each detector at three picture sizes, the survivors sorted by how big they are.

`scripts/eval-spotter.py --set pst900` gives one number for all survivors.
This shows where a detector fails: a survivor who fills a good part of the
picture is found, one who is small in it is not. For each model, picture
size (640, 960, 1280) and confidence it prints:
  IoU.5, IoU.3   part of all survivors that got a box, fitting well or loosely
  small          the same (loosely) for survivors under 1 % of the picture
  medium         for those of 1 to 5 %
  large          for those over 5 %
  flagged        part of the pictures with a survivor that got any box
  false          boxes in the pictures with no survivor, for each 100 of them
  ms             time for one picture; mostly reading and preparing it

    uv run --group spotter scripts/sweep-spotter.py PATH/TO/PST900_RGBT_Dataset yolo26s.pt yolo26m.pt

45 lines for 5 models take about 5 minutes on an RTX 4090. On a laptop it
is slow and takes the whole GPU: run it on a machine made for it.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_spotter", ROOT / "scripts" / "eval-spotter.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)  # survivors() and match(): the same boxes and the same rule as the main measurement

SIZES = (640, 960, 1280)
CONFS = (0.15, 0.25, 0.35)
BANDS = ("small", "medium", "large")


def band(box, width: int, height: int) -> str:
    part = (box[2] - box[0]) * (box[3] - box[1]) / (width * height)
    return "small" if part < 0.01 else "medium" if part < 0.05 else "large"


def main() -> None:
    p = argparse.ArgumentParser(description="Measure person detectors on PST900 by picture size and by the survivor's size.")
    p.add_argument("data", type=Path, help="the folder with train/ and test/")
    p.add_argument("models", nargs="+", help="weights: names ultralytics knows, or files")
    p.add_argument("--split", choices=("all", "train", "test"), default="all", help="which half; a detector trained on PST900 must be measured on test")
    p.add_argument("--device", help="cpu, mps, cuda (default: the best one here)")
    a = p.parse_args()

    import cv2
    import torch
    from ultralytics import YOLO

    pictures = sorted(a.data.glob(("*" if a.split == "all" else a.split) + "/rgb/*.png"))
    if not pictures:
        sys.exit(f"no pictures under {a.data}")
    truth = [ev.survivors(f.parents[1] / "labels" / f.name) for f in pictures]
    height, width = cv2.imread(str(pictures[0])).shape[:2]
    every = sum(len(t) for t in truth)
    with_one = sum(bool(t) for t in truth)
    empty = len(pictures) - with_one
    total = {k: sum(band(b, width, height) == k for t in truth for _, b in t) for k in BANDS}
    device = a.device or ("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")
    print(f"{len(pictures)} pictures, {every} survivors: " + ", ".join(f"{total[k]} {k}" for k in BANDS) + f"; {empty} pictures with none; {device}")
    print(f"{'model':<26}{'size':>5}{'conf':>6}{'IoU.5':>8}{'IoU.3':>8}{'small':>8}{'medium':>8}{'large':>8}{'flagged':>9}{'false':>7}{'ms':>6}", flush=True)

    for name in a.models:
        path = Path(name)
        if not path.exists() and path.parent == Path("."):
            path = ROOT / ".tools" / name
        shown = path.name if path.name != "best.pt" else path.parents[1].name
        model = YOLO(str(path))
        for size in SIZES:
            model.predict(str(pictures[0]), imgsz=size, device=device, verbose=False)  # the first one is slow: not timed
            start = time.monotonic()
            found = []
            for f in pictures:
                r = model.predict(str(f), classes=[0], conf=min(CONFS), imgsz=size, device=device, verbose=False)[0]
                found.append(list(zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist())))
            ms = (time.monotonic() - start) / len(pictures) * 1000
            for conf in CONFS:
                well = loosely = flagged = stray = 0
                hit = dict.fromkeys(BANDS, 0)
                for t, d in zip(truth, found):
                    tight, s = ev.match(t, d, conf, ev.IOU)
                    loose, _ = ev.match(t, d, conf, ev.LOOSE)
                    well += sum(tight)
                    loosely += sum(loose)
                    stray += 0 if t else s
                    flagged += bool(t) and any(c >= conf for _, c in d)
                    for ok, (_, box) in zip(loose, t):
                        hit[band(box, width, height)] += ok
                by_band = "".join(f"{hit[k] / total[k]:>8.0%}" if total[k] else f"{'-':>8}" for k in BANDS)
                print(
                    f"{shown[:25]:<26}{size:>5}{conf:>6.2f}{well / every:>8.1%}{loosely / every:>8.1%}{by_band}"
                    f"{flagged / with_one:>9.1%}{stray / max(empty, 1) * 100:>7.1f}{ms:>6.0f}",
                    flush=True,
                )


if __name__ == "__main__":
    main()
