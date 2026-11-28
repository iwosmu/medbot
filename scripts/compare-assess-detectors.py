#!/usr/bin/env python3
"""The person detectors of assess/ on E-FPDS and PST900, measured like the spotter's.

assess/ (on main) finds people with RT-DETRv2 or D-FINE; the spotter uses
YOLO. This runs assess/'s own detector code (assess.find.PersonDetector, its
pinned weights) on the same pictures as scripts/eval-spotter.py and
scripts/sweep-spotter.py, with the same boxes and the same matching rule, so
the numbers can stand next to each other.

It needs assess/'s environment, so run it from a checkout that has assess/:

    cd assess
    uv run --with opencv-python-headless python ../scripts/compare-assess-detectors.py \
        ../scripts/eval-spotter.py PATH/TO/efpds/test PATH/TO/PST900_RGBT_Dataset [MODEL ...]

With no MODEL it runs every detector assess/ has a pinned revision for. The
columns are those of the two scripts above. A confidence of one family is
not the confidence of the other: compare at the same number of false boxes,
not at the same threshold. About 3 minutes for four models on an RTX 4090.
"""
import importlib.util, sys, time
from pathlib import Path
from PIL import Image
from assess.find import REVISIONS, PersonDetector

spec = importlib.util.spec_from_file_location("ev", sys.argv[1]); ev = importlib.util.module_from_spec(spec); spec.loader.exec_module(ev)
efpds, pst = Path(sys.argv[2]), Path(sys.argv[3])
models = sys.argv[4:] or list(REVISIONS)
CONFS = (0.15, 0.25, 0.35, 0.5)
BANDS = ("small", "medium", "large")

def band(b):
    part = (b[2] - b[0]) * (b[3] - b[1]) / (1280 * 720)
    return "small" if part < 0.01 else "medium" if part < 0.05 else "large"

def run(det, pictures):
    det.warm_up(); found = []; start = time.monotonic()
    for f in pictures:
        with Image.open(f) as im:
            found.append([((b.x1, b.y1, b.x2, b.y2), b.confidence) for b in det.detect(im.convert("RGB"))])
    return found, (time.monotonic() - start) / len(pictures) * 1000

e_pics = sorted(f for f in efpds.rglob("*.png") if f.with_suffix(".txt").exists())
e_truth = [ev.labels(f.with_suffix(".txt")) for f in e_pics]
p_pics = sorted(pst.glob("*/rgb/*.png"))
p_truth = [ev.survivors(f.parents[1] / "labels" / f.name) for f in p_pics]
print(f"E-FPDS test: {len(e_pics)} pictures; PST900: {len(p_pics)} pictures, {sum(map(len, p_truth))} survivors", flush=True)

for name in models:
    det = PersonDetector(name, threshold=min(CONFS))
    short = name.split("/")[-1]
    print(f"\n== {name}@{det.revision[:8]} on {det.device}", flush=True)
    found, ms = run(det, e_pics)
    fallen = sum(f for t in e_truth for f, _ in t); upright = sum(not f for t in e_truth for f, _ in t); with_f = sum(any(f for f, _ in t) for t in e_truth)
    print(f"E-FPDS    {'conf':>6}{'fallen':>9}{'upright':>9}{'flagged':>9}{'false':>8}{'ms':>7}")
    for conf in CONFS:
        hf = hu = fl = stray = 0
        for t, d in zip(e_truth, found):
            hit, s = ev.match(t, d, conf); stray += s
            hf += sum(h for h, (f, _) in zip(hit, t) if f); hu += sum(h for h, (f, _) in zip(hit, t) if not f)
            fl += any(f for f, _ in t) and any(c >= conf for _, c in d)
        print(f"{short[:9]:<10}{conf:>6.2f}{hf/fallen:>9.1%}{hu/upright:>9.1%}{fl/with_f:>9.1%}{stray/len(e_pics)*100:>8.1f}{ms:>7.0f}", flush=True)
    found, ms = run(det, p_pics)
    for split in ("all", "test"):
        idx = [i for i, f in enumerate(p_pics) if split == "all" or f.parents[1].name == "test"]
        truth = [p_truth[i] for i in idx]; fnd = [found[i] for i in idx]
        every = sum(map(len, truth)); with_one = sum(bool(t) for t in truth); empty = len(idx) - with_one
        total = {k: sum(band(b) == k for t in truth for _, b in t) for k in BANDS}
        print(f"PST900 {split:<4} ({every} survivors) {'conf':>5}{'IoU.5':>8}{'IoU.3':>8}{'small':>8}{'medium':>8}{'large':>8}{'flagged':>9}{'false':>7}{'ms':>6}")
        for conf in CONFS:
            well = loosely = fl = stray = 0; hit = dict.fromkeys(BANDS, 0)
            for t, d in zip(truth, fnd):
                tight, s = ev.match(t, d, conf, ev.IOU); loose, _ = ev.match(t, d, conf, ev.LOOSE)
                well += sum(tight); loosely += sum(loose); stray += 0 if t else s
                fl += bool(t) and any(c >= conf for _, c in d)
                for ok, (_, box) in zip(loose, t): hit[band(box)] += ok
            print(f"{short[:27]:<28}{conf:>5.2f}{well/every:>8.1%}{loosely/every:>8.1%}" + "".join(f"{hit[k]/total[k]:>8.0%}" for k in BANDS) + f"{fl/with_one:>9.1%}{stray/empty*100:>7.1f}{ms:>6.0f}", flush=True)
