from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from assess.assess import Evidence
from assess.find import Box
from assess.frames import find_ffmpeg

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
    """A real, small H.264 file made here with the ffmpeg command: moving grey bars, and optionally a picture pasted in from second 1."""
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        pytest.skip("ffmpeg is not installed")
    argv = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}",
            "-r", str(fps), "-i", "pipe:0", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]  # fmt: skip
    pasted = person.convert("RGB").resize(size) if person is not None else None
    frames = []
    for i in range(int(seconds * fps)):
        array = np.zeros((size[1], size[0], 3), dtype=np.uint8)
        array[:, (i * 8) % size[0] : (i * 8) % size[0] + 20] = 200
        image = Image.fromarray(array)
        if pasted is not None and i >= fps:
            image = pasted
        frames.append(image.tobytes())
    done = subprocess.run(argv, input=b"".join(frames), capture_output=True, timeout=60, check=False)
    if done.returncode != 0:
        pytest.skip(f"ffmpeg cannot write H.264 here: {done.stderr.decode(errors='replace').strip()[-200:]}")
    return path


@pytest.fixture
def video(tmp_path) -> Path:
    return make_video(tmp_path / "bars.mp4")
