from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest
from PIL import Image

from assess.assess import Evidence
from assess.find import Box

DATA = Path(__file__).parent / "data"


class CannedProvider:
    """A stand-in model for tests: it answers with the text it was given. Tests only."""

    provider = "test"
    model = "canned"
    licence = None

    def __init__(self, text: str):
        self.text = text
        self.calls: list[dict] = []

    def answer(self, *, system, prompt, images, schema) -> str:
        self.calls.append({"system": system, "prompt": prompt, "images": images, "schema": schema})
        return self.text


@pytest.fixture
def person_image() -> Image.Image:
    return Image.open(DATA / "lying-person.jpg").convert("RGB")


@pytest.fixture
def evidence(person_image) -> list[Evidence]:
    box = Box(100.0, 170.0, 630.0, 355.0, 0.95)
    return [
        Evidence(id="img1", image=person_image, frame_index=10, time_s=1.0, person=box, file="images/f000010.jpg"),
        Evidence(id="img2", image=person_image, frame_index=40, time_s=4.0, person=box, file="images/f000040.jpg"),
    ]


def make_video(path: Path, seconds: float = 4.0, fps: int = 10, size=(320, 240), person: Image.Image | None = None) -> Path:
    """A real, small H.264 file made here: moving grey bars, and optionally a picture pasted in from second 1."""
    container = av.open(str(path), mode="w")
    stream = container.add_stream("libx264", rate=fps)
    stream.width, stream.height = size
    stream.pix_fmt = "yuv420p"
    stream.time_base = Fraction(1, fps)
    for i in range(int(seconds * fps)):
        array = np.zeros((size[1], size[0], 3), dtype=np.uint8)
        array[:, (i * 8) % size[0] : (i * 8) % size[0] + 20] = 200
        image = Image.fromarray(array)
        if person is not None and i >= fps:
            image = person.resize(size)
        frame = av.VideoFrame.from_image(image)
        frame.pts = i
        for packet in stream.encode(frame):
            container.mux(packet)
    for packet in stream.encode():
        container.mux(packet)
    container.close()
    return path


@pytest.fixture
def video(tmp_path) -> Path:
    return make_video(tmp_path / "bars.mp4")
