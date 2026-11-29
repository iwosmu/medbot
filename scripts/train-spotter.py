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

More pictures, each optional:

  --pstrgb DIR   PST-RGB, the larger set of the same project (rgb/, labels/).
                 Its recordings 31 to 62 are PST900's and are left out. Of
                 the others, PSTRGB_TRAIN below are trained on. `exyn`,
                 `ghost` and `darpa_yt` are never trained on: measure on
                 them with `eval-spotter.py --set pstrgb --sites exyn,ghost,darpa_yt`.
  --coco DIR     COCO's annotations/instances_train2017.json; the pictures
                 it picks are fetched into DIR/train2017/ when missing.
                 A random part of its everyday pictures (--coco-pictures),
                 with all 80 kinds of thing marked, so that the detector
                 keeps what it knew. The first run without it boxed 61 % of
                 the people in everyday pictures; before training, 91 %.
  --augment      Spoil the training pictures the way a rescue does: darker,
                 noisier, blurred by movement, squeezed by the video link,
                 hazy, partly covered. Needs albumentations:
                 `uv run --group spotter --with albumentations ...`.
                 The haze is a grey veil, not smoke lit by a lamp.

What this cannot show: PST900 and PST-RGB are one project, mostly one mine,
and the survivor wears the same yellow vest. Measure the result on the sets
of `eval-spotter.py`, COCO among them.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_spotter", ROOT / "scripts" / "eval-spotter.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)  # for survivors(): the boxes are made the same way as when measuring


# The recordings of PST-RGB to train on, by a word in the name: another building, two phones, the
# mine again, and three places with nobody. The rest (exyn, ghost, darpa_yt) is for measuring only.
PSTRGB_TRAIN = ("b227", "no9_cell", "nexus5", "no9_mine", "levine", "biomed", "stix")
PSTRGB_CHOOSE = (24, 25, 67, 70)  # the other robots' recordings that judge-spotter.py chooses on; --final trains on them too


def augmentations() -> list:
    """What a rescue does to a picture. Each is used on some pictures only."""
    import albumentations as A

    return [
        A.RandomBrightnessContrast(brightness_limit=(-0.5, 0.1), contrast_limit=(-0.3, 0.2), p=0.4),  # mostly darker
        A.RandomGamma(gamma_limit=(100, 220), p=0.3),  # dark parts darker still
        A.GaussNoise(std_range=(0.03, 0.12), noise_scale_factor=0.5, p=0.3),  # a camera in the dark
        A.MotionBlur(blur_limit=(5, 17), p=0.25),  # a walking robot
        A.ImageCompression(quality_range=(25, 70), p=0.3),  # the video link
        # Haze: an even grey veil, which is less contrast and more light. Albumentations' own RandomFog and
        # ISONoise take 0.6 s and 0.14 s for one picture and made an epoch four times as long.
        A.RandomBrightnessContrast(brightness_limit=(0.1, 0.35), contrast_limit=(-0.65, -0.3), p=0.15),
        A.CoarseDropout(num_holes_range=(1, 4), hole_height_range=(0.05, 0.2), hole_width_range=(0.05, 0.2), fill=0, p=0.2),  # something in the way
    ]


def link(source: Path, target: Path) -> None:
    if not target.exists():
        os.symlink(source.resolve(), target)


def add_pstrgb(folder: Path, out: Path, final: bool = False) -> list[int]:
    """Put PST-RGB's training recordings with the others; with `final`, the choose-on recordings too."""
    count = [0, 0]
    for p in sorted((folder / "rgb").glob("*.png")):
        number = int(p.name[:2])
        if 31 <= number <= 62 or not (any(word in p.name for word in PSTRGB_TRAIN) or (final and number in PSTRGB_CHOOSE)):
            continue
        link(p, out / "images" / "train" / ("pstrgb_" + p.name))
        lines = [f"0 {(x1 + x2) / 2 / 1280:.6f} {(y1 + y2) / 2 / 720:.6f} {(x2 - x1) / 1280:.6f} {(y2 - y1) / 720:.6f}" for _, (x1, y1, x2, y2) in ev.survivors(folder / "labels" / p.name)]
        (out / "labels" / "train" / ("pstrgb_" + p.stem + ".txt")).write_text("\n".join(lines))
        count[0] += 1
        count[1] += len(lines)
    return count


def fetch(wanted: list[tuple[str, Path]]) -> None:
    """Download the pictures that are not there yet. All of train2017 is 18 GB; a few thousand pictures are under 1 GB."""
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor

    missing = [(url, path) for url, path in wanted if not path.exists()]
    if not missing:
        return
    print(f"COCO: fetching {len(missing)} pictures", flush=True)
    missing[0][1].parent.mkdir(parents=True, exist_ok=True)

    def get(item) -> None:
        url, path = item
        if not url.startswith("http://images.cocodataset.org/"):
            raise ValueError(f"not a COCO address: {url}")
        part = path.with_suffix(".part")
        for attempt in range(6):  # many lookups at once make the name service fail now and then
            try:
                urllib.request.urlretrieve(url, part)  # noqa: S310 (the address is checked above)
                break
            except OSError:
                if attempt == 5:
                    raise
                time.sleep(2 * (attempt + 1))
        os.replace(part, path)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(get, missing))


COCO_FIRST, COCO_HELD = 4000, 500  # of the shuffled pictures: the first 4,000 to train on, the next 500 always held back


def add_coco(folder: Path, out: Path, names: dict, train: int) -> list[int]:
    """Put a random part of COCO's train2017 with the others, every kind of thing marked.

    `train` pictures to train on; the 500 after the first 4,000 only pick the epoch and are
    what judge-spotter.py chooses on, so more than 4,000 skips over them.
    """
    import random

    data = json.loads((folder / "annotations" / "instances_train2017.json").read_text())
    index = {name: i for i, name in names.items()}
    kind = {c["id"]: index[c["name"]] for c in data["categories"]}  # by name: COCO's own numbers have gaps
    boxes: dict[int, list] = {}
    for a in data["annotations"]:
        if not a["iscrowd"]:
            boxes.setdefault(a["image_id"], []).append((kind[a["category_id"]], a["bbox"]))
    images = sorted(data["images"], key=lambda i: i["id"])
    random.Random(0).shuffle(images)  # the same pictures every time
    held = images[COCO_FIRST : COCO_FIRST + COCO_HELD]
    chosen = images[: min(train, COCO_FIRST)] + images[COCO_FIRST + COCO_HELD : COCO_HELD + max(train, COCO_FIRST)]
    fetch([(im["coco_url"], folder / "train2017" / im["file_name"]) for im in chosen + held])
    count = [0, 0]
    for part, some in (("train", chosen), ("val", held)):
        for im in some:
            link(folder / "train2017" / im["file_name"], out / "images" / part / ("coco_" + im["file_name"]))
            w, h = im["width"], im["height"]
            lines = [f"{k} {(x + bw / 2) / w:.6f} {(y + bh / 2) / h:.6f} {bw / w:.6f} {bh / h:.6f}" for k, (x, y, bw, bh) in boxes.get(im["id"], []) if bw > 1 and bh > 1]
            (out / "labels" / part / ("coco_" + Path(im["file_name"]).stem + ".txt")).write_text("\n".join(lines))
            if part == "train":
                count[0] += 1
                count[1] += sum(line.startswith("0 ") for line in lines)
    return count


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


def prepare(
    data: Path, out: Path, hold: list[str], names: dict, efpds: Path | None, every: int,
    pstrgb: Path | None = None, coco: Path | None = None, coco_pictures: int = 0, final: bool = False,
) -> Path:  # fmt: skip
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
        part = "val" if recording(p) in held and not final else "train"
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
    if pstrgb:
        t = add_pstrgb(pstrgb, out, final)
        print(f"PST-RGB train ({', '.join(PSTRGB_TRAIN)}{', and recordings 24, 25, 67, 70' if final else ''}): {t[0]} pictures, {t[1]} survivors")
    if coco:
        t = add_coco(coco, out, names, coco_pictures)
        print(f"COCO train: {t[0]} pictures, {t[1]} people; held back: {COCO_HELD} other pictures")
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
    p.add_argument("--pstrgb", type=Path, help="PST-RGB's folder (rgb/, labels/), to mix in its training recordings")
    p.add_argument("--coco", type=Path, help="COCO's folder (train2017/, annotations/instances_train2017.json), to mix in")
    p.add_argument("--coco-pictures", type=int, default=4000, help="how many COCO pictures to train on; 500 others pick the epoch")
    p.add_argument("--augment", action="store_true", help="spoil the training pictures: dark, noise, blur, compression, haze, cover")
    p.add_argument("--epochs", type=int, default=20)
    p.add_argument("--lr", type=float, default=0.0002, help="the size of a training step at the start")
    p.add_argument("--freeze", type=int, default=10, help="how many of the first layers to leave as they are (10: the backbone)")
    p.add_argument("--size", type=int, default=960, help="the picture's longer side while training")
    p.add_argument("--batch", type=int, default=16)
    p.add_argument("--seed", type=int, default=0, help="another number gives another run of the same recipe: how much do two runs differ by chance?")
    p.add_argument("--save-every", type=int, default=-1, help="also keep the weights of each N-th epoch (weights/epochN.pt), to pick the epoch with judge-spotter.py")
    p.add_argument("--close-mosaic", type=int, default=10, help="for the last N epochs the library stops joining four pictures into one; 0 keeps joining to the end")
    p.add_argument("--scale", help="LOW,HIGH: each training picture is resized by a random factor in this range (the library's own: 0.5,1.5); a lower LOW shows smaller, farther people")
    p.add_argument("--cosine", action="store_true", help="let the step size fall along a cosine, not a straight line")
    p.add_argument("--hold", default="35_bag5a,39_bag8,40_bag8a,55_bag18", help="the recordings of train/ to hold back for picking the best epoch, with commas")
    p.add_argument("--final", action="store_true", help="the last run, once the recipe is chosen: train on the choose-on recordings too (PST900's held-back ones, PST-RGB 24, 25, 67, 70)")
    p.add_argument("--device", default="0")
    a = p.parse_args()

    from ultralytics import YOLO

    path = Path(a.model)
    if not path.exists() and path.parent == Path("."):
        path = ROOT / ".tools" / a.model
    model = YOLO(str(path))
    if model.names[0] != "person":
        sys.exit(f"{path.name}: its class 0 is {model.names[0]!r}, not 'person'")
    name = a.name or f"{path.stem}-mine-{a.size}"
    # Each run has its own prepared folder: two runs at once must not clear each other's pictures.
    yaml = prepare(a.data, a.out / "prepared" / name, a.hold.split(","), model.names, a.efpds, a.efpds_every, a.pstrgb, a.coco, a.coco_pictures, a.final)
    extra = {"augmentations": augmentations()} if a.augment else {}
    if a.scale:
        extra["scale"] = tuple(float(v) for v in a.scale.split(","))
    model.train(
        data=str(yaml), epochs=a.epochs, imgsz=a.size, batch=a.batch, device=a.device,
        optimizer="AdamW", lr0=a.lr, freeze=a.freeze, warmup_epochs=1, seed=a.seed, save_period=a.save_every, cos_lr=a.cosine, close_mosaic=a.close_mosaic, **extra,
        project=str((a.out / "runs").resolve()), name=name, exist_ok=True, plots=False, verbose=False,
    )  # fmt: skip
    print(f"best weights: {a.out / 'runs' / name / 'weights' / 'best.pt'}")


if __name__ == "__main__":
    main()
