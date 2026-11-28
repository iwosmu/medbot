#!/usr/bin/env python3
"""How much worse does a detector get when the picture is spoiled?

Each picture is made dark, noisy, blurred by movement, hazy, or dark and
noisy, at one fixed strength, with numpy and OpenCV here (not with the code
that spoils pictures in training). For each detector and set it prints the
part of the people boxed, clean and spoiled. The haze is an even grey veil;
it says little about real smoke.

    uv run --group spotter scripts/spoil-spotter.py DATA yolo26m.pt PATH/TO/best.pt ...

DATA is one folder with the four sets under fixed names:
    DATA/pst900/PST900_RGBT_Dataset   DATA/pstrgb/PSTRGB_Dataset
    DATA/efpds/test                   DATA/coco  (val2017/, annotations/)
Confidence 0.35, picture size 640. Run it on a machine with a strong GPU.
COCO: the first 1,000 pictures only.
"""
import importlib.util, sys
from pathlib import Path
import cv2, numpy as np
from ultralytics import YOLO
spec = importlib.util.spec_from_file_location("ev", "scripts/eval-spotter.py"); ev = importlib.util.module_from_spec(spec); spec.loader.exec_module(ev)
DATA = Path(sys.argv[1]); CONF = 0.35
rng = np.random.default_rng(0)
def dark(im): return (255 * (im / 255.0) ** 2.2 * 0.5).astype(np.uint8)
def noise(im): return np.clip(im.astype(np.float32) + rng.normal(0, 20, im.shape), 0, 255).astype(np.uint8)
def blur(im):
    k = np.zeros((15, 15), np.float32); k[7, :] = 1 / 15
    return cv2.filter2D(im, -1, k)
def haze(im): return (0.5 * im + 0.5 * 200).astype(np.uint8)
def dark_noise(im): return noise(dark(im))
SPOIL = {"clean": lambda im: im, "dark": dark, "noise": noise, "blur": blur, "haze": haze, "dark+noise": dark_noise}
sets = {}
P = DATA / "pst900/PST900_RGBT_Dataset"; pics = sorted(P.glob("test/rgb/*.png"))
sets["mine, unseen: survivors"] = (pics, [ev.survivors(f.parents[1] / "labels" / f.name) for f in pics], lambda f: True)
R = DATA / "pstrgb/PSTRGB_Dataset"; pics = sorted(f for f in (R / "rgb").glob("*.png") if not 31 <= int(f.name[:2]) <= 62 and any(w in f.name for w in ("exyn", "ghost")))
sets["other robots: survivors"] = (pics, [ev.survivors(R / "labels" / f.name) for f in pics], lambda f: True)
pics = sorted(f for f in (DATA / "efpds/test").rglob("*.png") if f.with_suffix(".txt").exists())
sets["E-FPDS: fallen"] = (pics, [ev.labels(f.with_suffix(".txt")) for f in pics], lambda f: f)
pics, truth = ev.coco_people(DATA / "coco")
sets["COCO: larger people"] = (pics[:1000], truth[:1000], lambda f: f)
images = {t: [cv2.imread(str(f)) for f in p] for t, (p, _, _) in sets.items()}
print(f"{'':<26}" + "".join(f"{k:>12}" for k in SPOIL), flush=True)
for name in sys.argv[2:]:
    path = Path(name) if Path(name).exists() else Path(".tools") / name
    shown = path.name if path.name != "best.pt" else path.parents[1].name
    m = YOLO(str(path)); print(f"== {shown}", flush=True)
    for title, (pics, truth, pick) in sets.items():
        n = sum(pick(f) for t in truth for f, _ in t); cells = []
        for spoil in SPOIL.values():
            h = 0
            for im, t in zip(images[title], truth):
                r = m.predict(spoil(im), classes=[0], conf=CONF, imgsz=640, device=0, verbose=False)[0]
                hit, _ = ev.match(t, list(zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist())), CONF)
                h += sum(ok for ok, (f, _) in zip(hit, t) if pick(f))
            cells.append(f"{h / n:>12.1%}")
        print(f"{title:<26}" + "".join(cells), flush=True)
