#!/usr/bin/env python3
"""Several detectors on the same pictures: one part to choose between them, another to report.

Once many training runs are compared, the pictures that pick the winner must
not be the pictures that the README's table is made of: a run can be lucky
on 125 survivors. So there are two parts, and no picture is in both, nor in
training:

  --part choose   PST900's four held-back recordings of train/ (also used to
                  pick the epoch); PST-RGB's recordings 24, 25, 67 and 70
                  (other robots, 102 survivors); E-FPDS's valid/; the 500 COCO pictures of
                  train2017 that train-spotter.py holds back.
  --part report   PST900's test/; PST-RGB's recordings 23, 64-66, 68, 69
                  and 71 (other robots, 147 survivors); E-FPDS's test/; COCO's val2017.

    uv run --group spotter scripts/judge-spotter.py DATA --part choose yolo26m.pt RUNS/a/weights/best.pt RUNS/b/weights/*.pt

DATA is one folder with the sets under fixed names:
    DATA/pst900/PST900_RGBT_Dataset   DATA/pstrgb/PSTRGB_Dataset
    DATA/efpds/{valid,test}           DATA/coco  (val2017/, train2017/, annotations/)

For each detector and each set it prints:
  boxed     part of the people that got a box at confidence 0.35 (IoU 0.5 or
            more), for each kind of person the set tells apart
  false     boxes on no labelled person at 0.35, for each 100 pictures
  AP        average precision: one number for all confidences together, so a
            detector cannot look better by just being surer of everything
  matched   part of the people boxed when the confidence is set so that this
            detector makes no more false boxes than the first one listed
            makes at 0.35; then the confidence that takes
`--json FILE` adds one line for each detector and set to FILE.

List the detector as it comes first: "matched" compares with it.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_spotter", ROOT / "scripts" / "eval-spotter.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

CONF = 0.35
LOWEST = 0.01  # boxes down to this confidence are kept, for AP
HOLD = ("35_bag5a", "39_bag8", "40_bag8a", "55_bag18")  # train-spotter.py's --hold
OTHER_ROBOTS = {"choose": (24, 25, 67, 70), "report": (23, 64, 65, 66, 68, 69, 71)}  # PST-RGB recordings never trained on (exyn, ghost, darpa_yt)
COCO_TRAINED, COCO_HELD = 4000, 500  # train-spotter.py: the first 4,000 of its shuffle are trained on, the next 500 held back


def coco_held(folder: Path):
    """The COCO train2017 pictures that training holds back, with their people: (large, box)."""
    data = json.loads((folder / "annotations" / "instances_train2017.json").read_text())
    person = next(c["id"] for c in data["categories"] if c["name"] == "person")
    images = sorted(data["images"], key=lambda i: i["id"])
    random.Random(0).shuffle(images)  # train-spotter.py's own order
    held = {im["id"]: im for im in images[COCO_TRAINED : COCO_TRAINED + COCO_HELD]}
    people: dict[int, list] = {}
    crowded = set()
    for a in data["annotations"]:
        if a["image_id"] in held and a["category_id"] == person:
            if a["iscrowd"]:
                crowded.add(a["image_id"])
            else:
                people.setdefault(a["image_id"], []).append(a["bbox"])
    pictures, truth = [], []
    for i, im in sorted(held.items()):
        if i in crowded:
            continue
        area = im["width"] * im["height"]
        pictures.append(folder / "train2017" / im["file_name"])
        truth.append([(w * h >= 0.01 * area, (x, y, x + w, y + h)) for x, y, w, h in people.get(i, [])])
    return pictures, truth


def sets(data: Path, part: str) -> dict:
    """title -> (pictures, the people in each, the kinds of person to count apart)."""
    out = {}
    survivor = [("survivors", lambda f: True)]
    p = data / "pst900" / "PST900_RGBT_Dataset"
    if part == "choose":
        pics = sorted(f for f in p.glob("train/rgb/*.png") if f.name.split("_rect_")[0] in HOLD)
        title = "PST900, held-back recordings"
    else:
        pics, title = sorted(p.glob("test/rgb/*.png")), "PST900, test recordings"
    out[title] = (pics, [ev.survivors(f.parents[1] / "labels" / f.name) for f in pics], survivor)
    r = data / "pstrgb" / "PSTRGB_Dataset"
    pics = sorted(f for f in (r / "rgb").glob("*.png") if int(f.name[:2]) in OTHER_ROBOTS[part])
    out["PST-RGB, other robots"] = (
        pics, [ev.survivors(r / "labels" / f.name) for f in pics], survivor,
    )  # fmt: skip
    folder = data / "efpds" / ("valid" if part == "choose" else "test")
    pics = sorted(f for f in folder.rglob("*.png") if f.with_suffix(".txt").exists())
    out[f"E-FPDS {folder.name}"] = (pics, [ev.labels(f.with_suffix(".txt")) for f in pics], [("fallen", lambda f: f), ("upright", lambda f: not f)])
    pics, truth = coco_held(data / "coco") if part == "choose" else ev.coco_people(data / "coco")
    out["COCO, held back of train2017" if part == "choose" else "COCO val2017"] = (pics, truth, [("large", lambda f: f), ("small", lambda f: not f)])
    return out


def pair(truth, found):
    """Give each box, surest first, to the person it covers best (as ev.match does).

    Returns (for each person the confidence of its box, or 0; the confidences of the boxes on nobody).
    A box never changes what a surer box got, so one pass serves every confidence.
    """
    got = [0.0] * len(truth)
    stray = []
    for box, c in sorted(found, key=lambda f: -f[1]):
        best, best_iou = None, ev.IOU
        for i, (_, t) in enumerate(truth):
            v = ev.iou(box, t)
            if not got[i] and v >= best_iou:
                best, best_iou = i, v
        if best is None:
            stray.append(c)
        else:
            got[best] = c
    return got, stray


def average_precision(hits: list[float], strays: list[float], people: int) -> float:
    """The area under precision against recall, boxes taken surest first."""
    if not people:
        return float("nan")
    marks = sorted([(c, 1) for c in hits if c] + [(c, 0) for c in strays], reverse=True)
    points, tp = [], 0
    for n, (_, good) in enumerate(marks, 1):
        tp += good
        points.append((tp / people, tp / n))
    area, best, after = 0.0, 0.0, None
    for recall, precision in reversed(points):  # precision at a recall: the best at that recall or beyond
        if after is not None:
            area += (after - recall) * best
        best = max(best, precision)
        after = recall
    return area + (after or 0.0) * best


RFDETR_STOCK = {"rfdetr-nano": "RFDETRNano", "rfdetr-small": "RFDETRSmall", "rfdetr-medium": "RFDETRMedium", "rfdetr-large": "RFDETRLarge"}


def detector(name: str, size: int, device: str):
    """(the name to print, a function: picture -> [(box, confidence)] for the people in it).

    Ultralytics weights (.pt) are the usual case. RF-DETR, another family (needs `pip install rfdetr`), is
    given as rfdetr-medium / rfdetr-large for the weights as they come, or as a .pth / .ckpt file of a
    training run. RF-DETR squeezes every picture to its own square size, so --size does not apply to it.
    """
    if name in RFDETR_STOCK or name.endswith((".pth", ".ckpt")):
        import rfdetr

        model = getattr(rfdetr, RFDETR_STOCK[name])() if name in RFDETR_STOCK else rfdetr.RFDETR.from_checkpoint(name)

        def find(picture: Path):
            d = model.predict(str(picture), threshold=LOWEST)
            kinds = d.data.get("class_name")  # the class numbers are COCO's own ids, with gaps: go by the name
            person = [k == "person" for k in kinds] if kinds is not None else [k == 1 for k in d.class_id.tolist()]
            return [(box, float(c)) for box, c, ok in zip(d.xyxy.tolist(), d.confidence.tolist(), person) if ok]

        path = Path(name)
        return (f"{path.parent.name}/{path.stem}" if path.suffix else name), find
    from ultralytics import YOLO

    path = Path(name)
    if not path.exists() and path.parent == Path("."):
        path = ROOT / ".tools" / name
    model = YOLO(str(path))

    def find(picture: Path):
        r = model.predict(str(picture), classes=[0], conf=LOWEST, imgsz=size, device=device, verbose=False)[0]
        return list(zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist()))

    return shown(path), find


def shown(path: Path) -> str:
    if path.parent.name == "weights":
        return path.parents[1].name + ("" if path.name == "best.pt" else "/" + path.stem)
    return path.name


def main() -> None:
    p = argparse.ArgumentParser(description="Compare person detectors on pictures kept apart for choosing or for reporting.")
    p.add_argument("data", type=Path, help="the folder with pst900/, pstrgb/, efpds/, coco/")
    p.add_argument("models", nargs="+", help="weights; the first is the one the others are compared with")
    p.add_argument("--part", choices=("choose", "report"), required=True)
    p.add_argument("--size", type=int, default=640, help="the picture's longer side as the detector sees it")
    p.add_argument("--only", help="take only the sets with one of these words in the title, with commas (e.g. PST)")
    p.add_argument("--json", type=Path, help="add one line for each detector and set to this file")
    p.add_argument("--device", default="0")
    a = p.parse_args()

    todo = sets(a.data, a.part)
    if a.only:
        todo = {t: v for t, v in todo.items() if any(w in t for w in a.only.split(","))}
    for title, (pics, truth, kinds) in todo.items():
        if not pics:
            sys.exit(f"{title}: no pictures under {a.data}")
        counts = ", ".join(f"{sum(pick(f) for t in truth for f, _ in t)} {label}" for label, pick in kinds)
        print(f"{title}: {len(pics)} pictures, {counts}", flush=True)
    results: dict[str, dict[str, tuple]] = {}
    order = []
    for name in a.models:
        label, find = detector(name, a.size, a.device)
        order.append(label)
        for title, (pics, truth, _) in todo.items():
            results.setdefault(title, {})[label] = [pair(t, find(f)) for f, t in zip(pics, truth)]
        print(f"measured {label}", file=sys.stderr, flush=True)

    for title, (pics, truth, kinds) in todo.items():
        print(f"\n{title}, size {a.size}")
        print(f"{'detector':<34}" + "".join(f"{label:>11}" for label, _ in kinds) + f"{'false':>8}{'AP':>8}{'matched':>10}{'at':>6}")
        allowed = None
        for name in order:
            pairs = results[title][name]
            hits = [c for got, _ in pairs for c in got]
            strays = [c for _, stray in pairs for c in stray]
            flags = [f for t in truth for f, _ in t]
            people = len(flags)
            false = sum(c >= CONF for c in strays)
            if allowed is None:
                allowed = false
            level = next(t / 100 for t in range(5, 100) if sum(c >= t / 100 for c in strays) <= allowed)
            cells = []
            for _, pick in kinds:
                n = sum(pick(f) for f in flags)
                cells.append(sum(c >= CONF for c, f in zip(hits, flags) if pick(f)) / n if n else float("nan"))
            ap = average_precision(hits, strays, people)
            matched = sum(c >= level for c in hits) / people if people else float("nan")
            print(
                f"{name[:33]:<34}" + "".join(f"{v:>11.1%}" for v in cells)
                + f"{false / len(pics) * 100:>8.1f}{ap:>8.3f}{matched:>10.1%}{level:>6.2f}"
            )  # fmt: skip
            if a.json:
                row = {"set": title, "size": a.size, "detector": name, "boxed": dict(zip((k for k, _ in kinds), cells)),
                       "false_per_100": false / len(pics) * 100, "ap": ap, "matched": matched, "matched_at": level}  # fmt: skip
                with a.json.open("a") as out:
                    out.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main()
