#!/usr/bin/env python3
"""Teach a person detector the coal mine: fine-tune it on PST900's training half.

The detectors as they come miss most survivors in PST900 (see the README).
This takes one of them and trains it further on the pictures from PST900's
training recordings, with one class, "person": every survivor label
becomes a person box. Run it on a machine with a strong GPU.

    uv run --group spotter scripts/train-spotter.py PATH/TO/PST900_RGBT_Dataset --out PATH/TO/runs --model yolo26m.pt

PST900 is split by recording: 27 recordings in train/, 5 others in test/.
Here four recordings of train/ (--hold) are held back to pick the best
epoch: about a quarter of the survivors, and one recording with nobody.
test/ is not touched at all: measure the result on
it with `scripts/eval-spotter.py --set pst900 --split test DATA WEIGHTS`.

The result is OUT/NAME/weights/best.pt. Give it to the spotter with
`medbot --spot --spot-model PATH/best.pt`.

What this cannot show: PST900 is one mine and a few rooms. A detector that
has learnt it may have unlearnt people elsewhere. Check it on E-FPDS too.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_spotter", ROOT / "scripts" / "eval-spotter.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)  # for survivors(): the boxes are made the same way as when measuring


def recording(picture: Path) -> str:
    return picture.name.split("_rect_")[0]  # 31_bag1a_rect_rgb_frame0000000007.png -> 31_bag1a


def prepare(data: Path, out: Path, hold: list[str]) -> Path:
    """Write PST900's train/ half in the layout ultralytics reads; return the dataset's YAML file."""
    import cv2

    pictures = sorted((data / "train" / "rgb").glob("*.png"))
    if not pictures:
        sys.exit(f"no pictures in {data}/train/rgb")
    held = set(hold)
    unknown = held - {recording(p) for p in pictures}
    if unknown:
        sys.exit(f"--hold names recordings that train/ does not have: {', '.join(sorted(unknown))}")
    for old in (out / "images").glob("*/*"):  # a run with another --hold left its pictures here
        old.unlink()
    for old in (out / "labels").glob("*/*.txt"):
        old.unlink()
    count = {"train": [0, 0], "val": [0, 0]}
    for p in pictures:
        part = "val" if recording(p) in held else "train"
        images, labels = out / "images" / part, out / "labels" / part
        images.mkdir(parents=True, exist_ok=True)
        labels.mkdir(parents=True, exist_ok=True)
        link = images / p.name
        if not link.exists():
            os.symlink(p.resolve(), link)
        h, w = cv2.imread(str(p)).shape[:2]
        lines = []
        for _, (x1, y1, x2, y2) in ev.survivors(data / "train" / "labels" / p.name):
            lines.append(f"0 {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}")
        (labels / p.with_suffix(".txt").name).write_text("\n".join(lines))  # an empty file: a picture with nobody
        count[part][0] += 1
        count[part][1] += len(lines)
    yaml = out / "pst900-person.yaml"
    yaml.write_text(f"path: {out.resolve()}\ntrain: images/train\nval: images/val\nnames:\n  0: person\n")
    print(f"train: {count['train'][0]} pictures, {count['train'][1]} survivors; held back ({', '.join(sorted(held))}): {count['val'][0]} pictures, {count['val'][1]} survivors")
    return yaml


def main() -> None:
    p = argparse.ArgumentParser(description="Fine-tune a person detector on PST900's training half.")
    p.add_argument("data", type=Path, help="the folder with train/ and test/")
    p.add_argument("--out", type=Path, required=True, help="where the prepared pictures and the runs go (outside git)")
    p.add_argument("--model", default="yolo26m.pt", help="the weights to start from")
    p.add_argument("--name", help="the run's name (default: the model's name and the size)")
    p.add_argument("--epochs", type=int, default=60)
    p.add_argument("--size", type=int, default=960, help="the picture's longer side while training")
    p.add_argument("--batch", type=int, default=16)
    p.add_argument("--hold", default="35_bag5a,39_bag8,40_bag8a,55_bag18", help="the recordings of train/ to hold back for picking the best epoch, with commas")
    p.add_argument("--device", default="0")
    a = p.parse_args()

    from ultralytics import YOLO

    yaml = prepare(a.data, a.out / "pst900-yolo", a.hold.split(","))
    path = Path(a.model)
    if not path.exists() and path.parent == Path("."):
        path = ROOT / ".tools" / a.model
    name = a.name or f"{path.stem}-pst900-{a.size}"
    YOLO(str(path)).train(
        data=str(yaml), epochs=a.epochs, imgsz=a.size, batch=a.batch, device=a.device, single_cls=True,
        project=str((a.out / "runs").resolve()), name=name, exist_ok=True, plots=False, verbose=False,
    )  # fmt: skip
    print(f"best weights: {a.out / 'runs' / name / 'weights' / 'best.pt'}")


if __name__ == "__main__":
    main()
