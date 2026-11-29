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
# The trained detector: its file is 213 MB in a private release, and it needs a fast way to run (CI has neither).
HAVE_TRAINED = person.model_path(person.TRAINED).is_file() and bool(person.fast_ways())
needs_trained = pytest.mark.skipif(not HAVE_TRAINED, reason="no .tools/models/yolo26x_spotter.onnx with a fast onnxruntime: run scripts/get-person-model.sh yolo26x_spotter")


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


def test_the_default_is_the_trained_detector_only_with_its_file_and_a_fast_way(tmp_path, monkeypatch):
    monkeypatch.setattr(person, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(person, "fast_ways", lambda: ["CoreMLExecutionProvider"])
    assert person.default_model() == "yolox_s"  # no file
    assert person.model_path().name == "yolox_s.onnx"  # what app.py names when the model is missing
    (tmp_path / "yolo26x_spotter.onnx").write_bytes(b"x")
    assert person.default_model() == "yolo26x_spotter"
    assert person.model_path().name == "yolo26x_spotter.onnx"
    monkeypatch.setattr(person, "fast_ways", lambda: [])  # a plain CPU: 1.8 s a look is too slow for the search
    assert person.default_model() == "yolox_s"
    assert person.model_path("yolox_tiny").name == "yolox_tiny.onnx"  # a name given is kept


def test_the_trained_detectors_output_becomes_boxes_in_the_picture():
    """Two places above the score and one below, in the 640 input of a 1280 x 720 picture (half size)."""
    out = np.zeros((84, 8400), np.float32)
    out[:5, 0] = (320, 180, 100, 40, 0.9)  # a lying person in the middle
    out[:5, 1] = (10, 350, 40, 40, 0.5)  # at the left edge and partly below the picture: cut to it
    out[:5, 2] = (500, 100, 50, 50, 0.2)  # too unsure
    out[5, 3] = 0.99  # a bicycle (class 1), not a person
    boxes = person.PersonDetector._people(out, 0.35, 0.5, 1280, 720)
    assert [(b.x0, b.y0, b.x1, b.y1) for b in boxes] == [(540.0, 320.0, 740.0, 400.0), (0.0, 660.0, 60.0, 720.0)]
    assert [b.score for b in boxes] == pytest.approx([0.9, 0.5])


def test_the_trained_detector_without_its_file_or_onnxruntime_says_what_to_do(tmp_path, monkeypatch):
    with pytest.raises(FileNotFoundError, match="get-person-model.sh yolo26x_spotter"):
        person.PersonDetector("yolo26x_spotter", path=tmp_path / "none.onnx")
    import builtins

    real = builtins.__import__

    def no_onnxruntime(name, *a, **k):
        if name == "onnxruntime":
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_onnxruntime)
    assert person.fast_ways() == []
    (tmp_path / "some.onnx").write_bytes(b"x")
    with pytest.raises(ValueError, match="uv sync --group detect"):  # ValueError: the search and the watch both catch it
        person.PersonDetector("yolo26x_spotter", path=tmp_path / "some.onnx")


def test_a_broken_file_for_the_trained_detector_is_an_oserror(tmp_path):
    pytest.importorskip("onnxruntime")
    (tmp_path / "broken.onnx").write_bytes(b"not a model")
    with pytest.raises(OSError, match="cannot load broken.onnx"):
        person.PersonDetector("yolo26x_spotter", path=tmp_path / "broken.onnx")


@needs_trained
def test_the_trained_detector_on_the_labelled_pictures():
    d = person.PersonDetector("yolo26x_spotter")
    assert d.turn is False  # one look: the turned look found no one more (docs/search.md)
    r = evaluate(d)
    s = r["summary"]
    assert s["none"]["false_boxes"] == 0
    assert s["lying"]["found"] == 16  # of 16; YOLOX-s finds 14
    assert s["sitting"]["found"] == 10  # of 10; YOLOX-s finds 9
    assert d.detect(np.full((480, 640, 3), 128, np.uint8)) == []


@needs_trained
def test_the_trained_model_is_loaded_once_and_warm_up_names_the_default(monkeypatch):
    a, b = person.PersonDetector("yolo26x_spotter"), person.PersonDetector("yolo26x_spotter")
    assert a.session is b.session  # the search, the lead and the people watch share one load
    monkeypatch.setattr(person, "default_model", lambda: "yolox_s")
    assert person.warm_up() == "yolox_s"  # nothing to load ahead for YOLOX: 0.4 s
