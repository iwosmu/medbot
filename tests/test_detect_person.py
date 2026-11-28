"""The person detector (medbot.detect.person) on the labelled pictures in tests/fixtures/people/.

The numbers are the ones docs/search.md gives. The model is fetched by scripts/get-person-model.sh (CI does
it); without it the tests that run the model are skipped and say why.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from medbot.detect import person
from medbot.detect.evaluate import FIXTURES, evaluate

HAVE = person.model_path("yolox_s").is_file()
needs_model = pytest.mark.skipif(not HAVE, reason="no .tools/models/yolox_s.onnx: run scripts/get-person-model.sh")


def test_every_test_picture_says_where_it_is_from_and_its_licence():
    pics = json.loads((FIXTURES / "labels.json").read_text())["pictures"]
    assert len(pics) == 33
    for p in pics:
        assert (FIXTURES / p["file"]).is_file(), p["file"]
        assert p["source"].startswith("https://commons.wikimedia.org/wiki/File:"), p["file"]
        assert p["licence"] in ("Public domain", "CC0", "CC BY 2.0", "CC BY-SA 2.0", "CC BY-SA 4.0"), p["file"]
        assert p["kind"] in ("lying", "sitting", "none") and (p["people"] == []) == (p["kind"] == "none")


def test_iou():
    a = person.Box(0, 0, 10, 10, 1)
    assert person.iou(a, a) == 1.0
    assert person.iou(a, person.Box(5, 0, 15, 10, 1)) == pytest.approx(50 / 150)
    assert person.iou(a, person.Box(20, 20, 30, 30, 1)) == 0.0


def test_an_unknown_model_or_a_missing_file_says_what_to_do(tmp_path):
    with pytest.raises(ValueError, match="unknown model"):
        person.PersonDetector("yolo_v99")
    with pytest.raises(FileNotFoundError, match="get-person-model.sh"):
        person.PersonDetector("yolox_s", path=tmp_path / "none.onnx")


@needs_model
def test_a_box_found_in_the_turned_picture_comes_back_in_the_pictures_own_pixels():
    """A person drawn lying across a wide picture: the turned look finds them standing, the box is put back."""
    import cv2

    d = person.PersonDetector("yolox_s")
    img = cv2.imread(str(FIXTURES / "lying-87.jpg"))
    h, w = img.shape[:2]
    for b in d.detect(img):
        assert 0 <= b.x0 < b.x1 <= w and 0 <= b.y0 < b.y1 <= h
    turned = [b for b in d._run(cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE))]
    assert turned, "the woman on the pavement is found standing in the turned picture"
    best = max(turned, key=lambda b: b.score)
    back = person.Box(best.y0, h - best.x1, best.y1, h - best.x0, best.score)
    assert back.w > back.h  # lying: wider than high in the picture itself


@needs_model
def test_on_the_labelled_pictures():
    r = evaluate(person.PersonDetector("yolox_s"))
    s = r["summary"]
    assert s["none"]["false_boxes"] == 0  # cats, dogs, a suitcase: no person
    assert s["lying"]["found"] >= 14  # of 16; missed: face down far on grass (66), far on a pavement (94)
    assert s["sitting"]["found"] >= 9  # of 10; missed: huddled, seen from behind (56), where a coat on a trolley is boxed instead
    missed = {p["file"] for p in r["pictures"] if p["kind"] != "none" and p["found"] == 0}
    assert missed <= {"lying-66.jpg", "lying-94.jpg", "sitting-56.jpg"}, missed


@needs_model
def test_nothing_in_an_empty_picture():
    d = person.PersonDetector("yolox_s")
    assert d.detect(np.full((480, 640, 3), 128, np.uint8)) == []
