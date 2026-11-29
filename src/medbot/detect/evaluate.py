"""How well the person detector does on the labelled pictures in tests/fixtures/people/ (labels.json).

  uv run python -m medbot.detect.evaluate [--model yolox_s] [--no-turn] [--out DIR]

A person counts as found when a box overlaps the labelled one by at least `HIT_IOU` (intersection over
union). A picture of kind "none" has no person: every box there is a false one. Boxes in the other pictures
that hit no labelled person are counted too, as "other boxes": they are often real people nobody labelled
(a crowd behind), sometimes not (a coat on a trolley). The time is the median of the pictures, on this machine.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from .person import MODELS, ROOT, Box, PersonDetector, default_model, iou

FIXTURES = ROOT / "tests" / "fixtures" / "people"
HIT_IOU = 0.3


def evaluate(detector: PersonDetector, folder: Path = FIXTURES, out: Path | None = None) -> dict:
    import cv2

    labels = json.loads((folder / "labels.json").read_text())["pictures"]
    rows, ms = [], []
    for pic in labels:
        img = cv2.imread(str(folder / pic["file"]))
        h, w = img.shape[:2]
        boxes = detector.detect(img)
        ms.append(detector.last_ms)
        people = [Box(a * w, b * h, c * w, d * h, 1.0) for a, b, c, d in pic["people"]]
        found = [any(iou(p, b) >= HIT_IOU for b in boxes) for p in people]
        other = [b for b in boxes if not any(iou(p, b) >= HIT_IOU for p in people)]
        rows.append({"file": pic["file"], "kind": pic["kind"], "view": pic["view"], "people": len(people), "found": sum(found),
                     "other_boxes": len(other), "best": round(max((b.score for b in boxes), default=0.0), 2)})  # fmt: skip
        if out is not None:
            out.mkdir(parents=True, exist_ok=True)
            for b in boxes:
                hit = b not in other
                cv2.rectangle(img, (int(b.x0), int(b.y0)), (int(b.x1), int(b.y1)), (0, 170, 0) if hit else (0, 0, 230), 2)
                cv2.putText(img, f"{b.score:.2f}", (int(b.x0) + 3, int(b.y0) + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
            for p in people:
                cv2.rectangle(img, (int(p.x0), int(p.y0)), (int(p.x1), int(p.y1)), (255, 255, 255), 1)
            cv2.imwrite(str(out / pic["file"]), img)
    summary = {}
    for kind in ("lying", "sitting", "none"):
        rs = [r for r in rows if r["kind"] == kind]
        pictures_found = sum(1 for r in rs if r["found"] > 0)
        summary[kind] = {"pictures": len(rs), "found": pictures_found, "false_boxes" if kind == "none" else "other_boxes": sum(r["other_boxes"] for r in rs)}
    return {"model": detector.name, "turn": detector.turn, "score_min": detector.score_min, "median_ms": round(statistics.median(ms), 1),
            "fps": round(1000 / statistics.median(ms), 1), "summary": summary, "pictures": rows}  # fmt: skip


def main() -> None:
    p = argparse.ArgumentParser(description="The person detector on the labelled test pictures.")
    p.add_argument("--model", default=default_model(), choices=list(MODELS))
    p.add_argument("--no-turn", action="store_true", help="do not look again at the picture turned a quarter round")
    p.add_argument("--turn", action="store_true", help="look again at the turned picture also with the trained detector, which does not by itself")
    p.add_argument("--out", type=Path, help="write the pictures with their boxes here")
    a = p.parse_args()
    r = evaluate(PersonDetector(a.model, turn=False if a.no_turn else True if a.turn else None), out=a.out)
    for row in r["pictures"]:
        print(f"{row['file']:18s} {row['view']:5s} found {row['found']}/{row['people']}  other boxes {row['other_boxes']}  best {row['best']}")
    print(json.dumps({k: v for k, v in r.items() if k != "pictures"}))


if __name__ == "__main__":
    main()
