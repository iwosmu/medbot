#!/usr/bin/env python3
"""Two detectors together: every box of either one, overlapping boxes merged (the surer one stays).

The simplest "stacking": no third model chooses. For each set it prints the
first detector alone ("as it comes"), the second alone ("trained") and both
together: the part of the people boxed, and the boxes that are on nobody.
What both find, either finds; the boxes on nobody add up.

    uv run --group spotter scripts/stack-spotter.py DATA yolo26m.pt PATH/TO/best.pt

DATA is one folder with the four sets under fixed names:
    DATA/pst900/PST900_RGBT_Dataset   DATA/pstrgb/PSTRGB_Dataset
    DATA/efpds/test                   DATA/coco  (val2017/, annotations/)
Confidence 0.35, picture size 640. Run it on a machine with a strong GPU.
"""
import importlib.util, sys
from pathlib import Path
import torch
from torchvision.ops import nms
from ultralytics import YOLO
spec = importlib.util.spec_from_file_location("ev", "scripts/eval-spotter.py"); ev = importlib.util.module_from_spec(spec); spec.loader.exec_module(ev)
DATA = Path(sys.argv[1]); A, B = sys.argv[2], sys.argv[3]; CONF = 0.35
def load(n): return YOLO(n if Path(n).exists() else ".tools/" + n)
ma, mb = load(A), load(B)
def run(m, pics):
    out = []
    for f in pics:
        r = m.predict(str(f), classes=[0], conf=CONF, imgsz=640, device=0, verbose=False)[0]
        out.append(list(zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist())))
    return out
def both(a, b):
    out = []
    for da, db in zip(a, b):
        d = da + db
        if not d: out.append([]); continue
        boxes = torch.tensor([x for x, _ in d]); conf = torch.tensor([c for _, c in d])
        out.append([d[i] for i in nms(boxes, conf, 0.6).tolist()])
    return out
def score(name, truth, found, kinds):
    # kinds: (label, pick) pairs over the (flag, box) truth entries
    cells = []
    for label, pick in kinds:
        n = sum(pick(f) for t in truth for f, _ in t); h = 0
        for t, d in zip(truth, found):
            hit, _ = ev.match(t, d, CONF); h += sum(ok for ok, (f, _) in zip(hit, t) if pick(f))
        cells.append(f"{label} {h / n:6.1%}" if n else f"{label}      -")
    empty = [d for t, d in zip(truth, found) if not t]
    stray_empty = sum(len(d) for d in empty) / max(len(empty), 1) * 100
    stray_all = sum(ev.match(t, d, CONF)[1] for t, d in zip(truth, found)) / len(truth) * 100
    print(f"  {name:<22}" + "  ".join(cells) + f"   boxes per 100 pictures with nobody {stray_empty:5.1f}   boxes on no labelled person per 100 pictures {stray_all:5.1f}", flush=True)
sets = {}
P = DATA / "pst900/PST900_RGBT_Dataset"; pics = sorted(P.glob("test/rgb/*.png"))
sets["PST900, unseen recordings"] = (pics, [ev.survivors(f.parents[1] / "labels" / f.name) for f in pics], [("survivors", lambda f: True)])
R = DATA / "pstrgb/PSTRGB_Dataset"; pics = sorted(f for f in (R / "rgb").glob("*.png") if not 31 <= int(f.name[:2]) <= 62 and any(w in f.name for w in ("exyn", "ghost", "darpa_yt")))
sets["PST-RGB: exyn, ghost, darpa_yt"] = (pics, [ev.survivors(R / "labels" / f.name) for f in pics], [("survivors", lambda f: True)])
pics = sorted(f for f in (DATA / "efpds/test").rglob("*.png") if f.with_suffix(".txt").exists())
sets["E-FPDS test"] = (pics, [ev.labels(f.with_suffix(".txt")) for f in pics], [("fallen", lambda f: f), ("upright", lambda f: not f)])
pics, truth = ev.coco_people(DATA / "coco")
sets["COCO val2017"] = (pics, truth, [("large", lambda f: f), ("small", lambda f: not f)])
for title, (pics, truth, kinds) in sets.items():
    print(f"{title}: {len(pics)} pictures", flush=True)
    fa, fb = run(ma, pics), run(mb, pics)
    score("as it comes", truth, fa, kinds); score("trained", truth, fb, kinds); score("both together", truth, both(fa, fb), kinds)
