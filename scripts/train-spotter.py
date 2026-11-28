#!/usr/bin/env python3
"""Teach a person detector the coal mine: fine-tune it on PST900's training half.

The detectors as they come miss most survivors in PST900 (see the README).
This takes one of them and trains it a little further on the pictures from
PST900's training recordings: every survivor label becomes a box of the
class "person" the detector already knows. Run it on a machine with a
strong GPU.

    uv run --group spotter scripts/train-spotter.py PATH/TO/PST900_RGBT_Dataset --efpds PATH/TO/efpds --out PATH/TO/runs --model yolo26m.pt

`--efpds` is the folder with E-FPDS's train/ and valid/ (not its test/,
which is for reporting only). Its fallen and upright people are mixed in so
that the detector keeps people in general and not only a survivor in this
mine.

Careful steps, because 182 survivors are few. The first try (2026-11-28)
trained everything at the library's own settings with a new one-class
output: it unlearnt people (0 % on E-FPDS) and learnt the training
recordings by heart (88 % on them, 10 % on test/). So here the detector
keeps its 80 classes, its first layers are frozen (--freeze), the steps
are small (--lr) and few (--epochs).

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
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_spotter", ROOT / "scripts" / "eval-spotter.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)  # for survivors(): the boxes are made the same way as when measuring


def recording(picture: Path) -> str:
    return picture.name.split("_rect_")[0]  # 31_bag1a_rect_rgb_frame0000000007.png -> 31_bag1a


def add_efpds(folder: Path, out: Path, part: str, every: int) -> list[int]:
    """Put each `every`-th picture of an E-FPDS split with the others; neighbours in it are nearly the same picture."""
    import cv2

    count = [0, 0]
    for p in sorted(f for f in folder.rglob("*.png") if f.with_suffix(".txt").exists())[::every]:
        link = out / "images" / part / ("efpds_" + p.name)
        if not link.exists():
            os.symlink(p.resolve(), link)
        h, w = cv2.imread(str(p)).shape[:2]
        lines = [f"0 {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}" for _, (x1, y1, x2, y2) in ev.labels(p.with_suffix(".txt"))]
        (out / "labels" / part / ("efpds_" + p.stem + ".txt")).write_text("\n".join(lines))
        count[0] += 1
        count[1] += len(lines)
    return count


def prepare(data: Path, out: Path, hold: list[str], names: dict, efpds: Path | None, every: int) -> Path:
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
    print(f"PST900 train: {count['train'][0]} pictures, {count['train'][1]} survivors; held back ({', '.join(sorted(held))}): {count['val'][0]} pictures, {count['val'][1]} survivors")
    if efpds:
        t, v = add_efpds(efpds / "train", out, "train", every), add_efpds(efpds / "valid", out, "val", every)
        print(f"E-FPDS train: {t[0]} pictures, {t[1]} people; held back (its valid/): {v[0]} pictures, {v[1]} people")
    yaml = out / "spotter.yaml"
    listed = "".join(f"  {i}: {json.dumps(n)}\n" for i, n in names.items())  # the detector's own classes; ours is 0, person
    yaml.write_text(f"path: {out.resolve()}\ntrain: images/train\nval: images/val\nnames:\n{listed}")
    return yaml


def main() -> None:
    p = argparse.ArgumentParser(description="Fine-tune a person detector on PST900's training half.")
    p.add_argument("data", type=Path, help="the folder with train/ and test/")
    p.add_argument("--out", type=Path, required=True, help="where the prepared pictures and the runs go (outside git)")
    p.add_argument("--model", default="yolo26m.pt", help="the weights to start from")
    p.add_argument("--name", help="the run's name (default: the model's name and the size)")
    p.add_argument("--efpds", type=Path, help="the folder with E-FPDS's train/ and valid/, to mix in")
    p.add_argument("--efpds-every", type=int, default=3, help="take each N-th E-FPDS picture")
    p.add_argument("--epochs", type=int, default=20)
    p.add_argument("--lr", type=float, default=0.0002, help="the size of a training step at the start")
    p.add_argument("--freeze", type=int, default=10, help="how many of the first layers to leave as they are (10: the backbone)")
    p.add_argument("--size", type=int, default=960, help="the picture's longer side while training")
    p.add_argument("--batch", type=int, default=16)
    p.add_argument("--hold", default="35_bag5a,39_bag8,40_bag8a,55_bag18", help="the recordings of train/ to hold back for picking the best epoch, with commas")
    p.add_argument("--device", default="0")
    a = p.parse_args()

    from ultralytics import YOLO

    path = Path(a.model)
    if not path.exists() and path.parent == Path("."):
        path = ROOT / ".tools" / a.model
    model = YOLO(str(path))
    if model.names[0] != "person":
        sys.exit(f"{path.name}: its class 0 is {model.names[0]!r}, not 'person'")
    yaml = prepare(a.data, a.out / "spotter-yolo", a.hold.split(","), model.names, a.efpds, a.efpds_every)
    name = a.name or f"{path.stem}-mine-{a.size}"
    model.train(
        data=str(yaml), epochs=a.epochs, imgsz=a.size, batch=a.batch, device=a.device,
        optimizer="AdamW", lr0=a.lr, freeze=a.freeze, warmup_epochs=1,
        project=str((a.out / "runs").resolve()), name=name, exist_ok=True, plots=False, verbose=False,
    )  # fmt: skip
    print(f"best weights: {a.out / 'runs' / name / 'weights' / 'best.pt'}")


if __name__ == "__main__":
    main()
