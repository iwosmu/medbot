"""Pictures of the floor map with the plan and the tracks on it."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .floor import FloorMap

PLAN, BELIEVED, TRUE = (30, 90, 220), (20, 160, 60), (220, 40, 40)


def render(
    floor: FloorMap,
    *,
    allowed: np.ndarray | None = None,
    lines: list[tuple[str, tuple[int, int, int], list[tuple[float, float]]]] = (),
    marks: list[tuple[str, tuple[int, int, int], tuple[float, float]]] = (),
    title: list[str] = (),
    scale: int = 3,
) -> Image.Image:
    """Grey: not seen. White: floor. Black: in the way. Orange: floor too close to something for the robot's centre."""
    h, w = floor.shape
    rgb = np.full((h, w, 3), 205, np.uint8)
    rgb[floor.floor] = (255, 255, 255)
    if allowed is not None:
        rgb[floor.floor & ~allowed] = (255, 214, 170)
    rgb[floor.occupied] = (0, 0, 0)
    im = Image.fromarray(rgb).resize((w * scale, h * scale), Image.NEAREST)
    d = ImageDraw.Draw(im)

    def px(p):
        return ((p[0] - floor.origin[0]) / floor.resolution * scale, (h - (p[1] - floor.origin[1]) / floor.resolution) * scale)

    for _, colour, points in lines:
        if len(points) > 1:
            d.line([px(p) for p in points], fill=colour, width=max(2, scale - 1))
    for _, colour, point in marks:
        x, y = px(point)
        d.ellipse([x - 6, y - 6, x + 6, y + 6], outline=colour, width=3)
    y = 6
    for text in title:
        d.text((8, y), text, fill=(0, 0, 0))
        y += 14
    for name, colour, _ in [*lines, *marks]:
        d.rectangle([8, y + 2, 20, y + 10], fill=colour)
        d.text((26, y), name, fill=(0, 0, 0))
        y += 14
    d.text((8, y), "orange: closer to a wall or to unseen floor than the robot's centre may go", fill=(120, 70, 0))
    return im


def save(image: Image.Image, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ignore = path.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")  # pictures of a real place: never in git
    image.save(path)
    return path
