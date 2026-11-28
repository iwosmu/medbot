"""Choose the pictures an assessment rests on.

From all sampled frames with a detected person, take a few, spread over
time. Spread matters: breathing and movement show only between pictures.
In each frame the person assessed is the detection with the highest
confidence times area. There is no tracking: with several people in view,
the person can change from frame to frame.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageFilter, ImageStat

from .find import Box


@dataclass
class Detected:
    """One sampled frame and the people found in it."""

    index: int
    time_s: float
    boxes: list[Box]
    image: Image.Image | None = None  # dropped for frames nobody will look at again
    file: str | None = None  # where the source image was written, relative to the report
    sharpness: float | None = None  # see sharpness(); None when not measured


def sharpness(image: Image.Image) -> float:
    """How much edge there is in the picture. Low for motion blur, defocus and fades. Only compared within one video."""
    small = image.convert("L").resize((320, max(1, round(320 * image.height / image.width))))
    edges = small.filter(ImageFilter.FIND_EDGES)
    edges = edges.crop((2, 2, edges.width - 2, edges.height - 2))  # the filter draws a false edge at the border
    return round(ImageStat.Stat(edges).mean[0], 2)


def main_person(boxes: list[Box], width: int, height: int) -> Box | None:
    if not boxes:
        return None
    frame_area = float(width * height) or 1.0
    return max(boxes, key=lambda b: b.confidence * (b.area / frame_area) ** 0.5)


def score(d: Detected, width: int, height: int) -> float:
    person = main_person(d.boxes, width, height)
    if person is None:
        return 0.0
    return person.confidence * (person.area / (float(width * height) or 1.0)) ** 0.5


def select(frames: list[Detected], width: int, height: int, count: int = 4) -> list[Detected]:
    """Up to `count` frames with a person: the best one of each equal slice of time."""
    with_person = [f for f in frames if f.boxes]
    if len(with_person) <= count:
        return with_person
    start, end = with_person[0].time_s, with_person[-1].time_s
    span = (end - start) or 1.0
    slices: list[list[Detected]] = [[] for _ in range(count)]
    for f in with_person:
        slices[min(count - 1, int((f.time_s - start) / span * count))].append(f)
    # A blurred frame is a poor witness: weigh each frame by its sharpness against the video's usual.
    measured = sorted(f.sharpness for f in with_person if f.sharpness is not None)
    usual = measured[len(measured) // 2] if measured else None

    def weighed(f: Detected) -> float:
        blur = min(1.0, f.sharpness / usual) if usual and f.sharpness is not None else 1.0
        return score(f, width, height) * blur**2

    chosen = [max(s, key=weighed) for s in slices if s]
    return sorted(chosen, key=lambda f: f.time_s)


def crop(image: Image.Image, box: Box, pad: float = 0.15) -> Image.Image:
    """The person, with some room around them."""
    w, h = box.x2 - box.x1, box.y2 - box.y1
    left = max(0, int(box.x1 - w * pad))
    top = max(0, int(box.y1 - h * pad))
    right = min(image.width, int(box.x2 + w * pad))
    bottom = min(image.height, int(box.y2 + h * pad))
    return image.crop((left, top, right, bottom))
