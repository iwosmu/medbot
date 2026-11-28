"""Shared by the tests/test_nav_*.py files: the stand-in robot on loopback, and small floor maps."""

import importlib.util
import struct
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fake_robot", ROOT / "scripts" / "fake-robot.py")
fake = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fake)

VX, VY, YAW, STAND_SIT = 320, 325, 321, 0x21010202


def velocities(datagrams: list[bytes]) -> list[tuple[int, float]]:
    """(code, value) of every velocity frame, yaw with the robot's sign (left positive)."""
    out = []
    for d in datagrams:
        if len(d) == 20:
            code, _, _, value = struct.unpack("<iiid", d)
            out.append((code, -value if code == YAW else value))
    return out


def simple_codes(datagrams: list[bytes]) -> list[int]:
    return [struct.unpack("<III", d)[0] for d in datagrams if len(d) == 12]


def write_map(directory: Path, rows: list[str], resolution: float = 0.1, origin=(0.0, 0.0), name: str = "room") -> Path:
    """A map from text: '.' floor, '#' in the way, '?' not seen. The first row is the top of the picture."""
    grey = {".": 254, "#": 0, "?": 205}
    im = Image.new("L", (len(rows[0]), len(rows)))
    im.putdata([grey[ch] for row in rows for ch in row])
    im.save(directory / f"{name}.png")
    yaml = directory / f"{name}.yaml"
    yaml.write_text(f"image: {name}.png\nresolution: {resolution}\norigin: [{origin[0]}, {origin[1]}, 0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n")
    return yaml


def open_floor(width_m: float, height_m: float, resolution: float = 0.1) -> list[str]:
    w, h = round(width_m / resolution), round(height_m / resolution)
    return ["#" * w] + ["#" + "." * (w - 2) + "#" for _ in range(h - 2)] + ["#" * w]
