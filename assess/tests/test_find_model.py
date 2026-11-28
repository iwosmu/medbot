"""The real detector on a real picture. Skipped when its weights are not in the local cache."""

import pytest
from PIL import Image

from assess.find import DEFAULT_MODEL, PersonDetector

pytestmark = pytest.mark.model


@pytest.fixture(scope="module")
def detector():
    from huggingface_hub import try_to_load_from_cache

    if not isinstance(try_to_load_from_cache(DEFAULT_MODEL, "config.json"), str):
        pytest.skip(f"{DEFAULT_MODEL} is not fetched yet: run `uv run assess find` once with a network")
    return PersonDetector(DEFAULT_MODEL)


def test_it_finds_the_lying_person(detector, person_image):
    boxes = detector.detect(person_image)
    assert boxes, "no person found in the test picture"
    best = boxes[0]
    assert best.confidence > 0.8
    assert best.x2 - best.x1 > 300 and best.y2 - best.y1 > 100  # the body, not a hand
    assert 0 <= best.x1 < best.x2 <= person_image.width and 0 <= best.y1 < best.y2 <= person_image.height
    assert boxes == sorted(boxes, key=lambda b: b.confidence, reverse=True)


def test_it_finds_nobody_in_an_empty_picture(detector):
    assert detector.detect(Image.new("RGB", (640, 360), (90, 90, 90))) == []


def test_the_report_names_the_weights(detector):
    assert detector.revision and len(detector.revision) == 40
    assert detector.device in ("mps", "cuda", "cpu")
