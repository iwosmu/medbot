"""Draw a captured phone track on the floor map, to see its drift against the walls.

    uv run python -m medbot.nav.track nav-local/captures/phone-pose-....jsonl \\
        --map nav-local/maps/scan-13-19-42.yaml --start 0,0,90

--start is where the ROBOT (or the hand that held the phone) stood on the
map when the capture began, and which way it faced: x, y in metres, heading
in degrees (0 = the map's +x, 90 = up the picture). The scan's own origin is
map (0, 0). The file comes from scripts/capture-phone-pose.py.

It prints the track's length, how far the end is from the start, the
tracking states, and how much of the track lies on cells that are in the way
or were not seen: a track through a wall is drift (or a wrong --start).
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from dataclasses import dataclass

from .. import phonepose
from ..files import MB, read_text
from . import draw
from .floor import FloorMap
from .phone import PhoneMount
from .pose import MapAnchor, Pose2D, PoseSample


@dataclass(frozen=True)
class Captured:
    """One pose from a capture: phonepose.parse's Pose and the time it was received."""

    pose: phonepose.Pose
    at: float

    def __getattr__(self, name):  # p, q, track, session, seq: as the pose has them
        return getattr(self.pose, name)


def read_capture(path: Path) -> tuple[list[Captured], int]:
    """(the poses in the file, how many datagrams were something else). medbot's one parser reads them."""
    poses, other = [], 0
    for line in read_text(path, (".jsonl", ".json", ".txt"), 512 * MB).splitlines():
        try:
            row = json.loads(line)
            data = bytes.fromhex(row["hex"])
        except (ValueError, KeyError, TypeError):
            continue  # the header line
        try:
            m = phonepose.parse(data)
        except phonepose.WireError:
            other += 1
            continue
        if isinstance(m, phonepose.Pose):
            poses.append(Captured(m, float(row.get("t", 0.0))))
    return poses, other


def on_map(poses: list[Captured], mount: PhoneMount, start: Pose2D) -> list[tuple[Captured, Pose2D, bool]]:
    """Each pose of the FIRST session as a map pose. The anchor is the first pose with normal tracking."""
    out, anchor = [], None
    for m in poses:
        if m.session != poses[0].session:
            break
        pose, level = mount.floor_pose(m.p, m.q)
        ok = m.track == "normal" and level
        if anchor is None:
            if not ok:
                continue
            anchor = MapAnchor.at(start, PoseSample(pose, m.at, frame=m.session))
        out.append((m, anchor.to_map(pose), ok))
    return out


def main() -> None:
    p = argparse.ArgumentParser(description="Draw a captured phone track on the floor map.")
    p.add_argument("capture", type=Path)
    p.add_argument("--map", type=Path, required=True)
    p.add_argument("--start", required=True, metavar="X,Y,DEG", help="the robot's pose on the map when the capture began")
    p.add_argument("--mount", default="0,0,0", metavar="FWD,LEFT,DEG", help="the camera against the robot's centre (default: at the centre, looking forward)")
    p.add_argument("--out", type=Path, help="the picture (default: next to the capture)")
    a = p.parse_args()
    x, y, deg = (float(v) for v in a.start.split(","))
    f, left, look = (float(v) for v in a.mount.split(","))
    floor = FloorMap.load(a.map)
    poses, other = read_capture(a.capture)
    if not poses:
        raise SystemExit(f"{a.capture}: no phone pose v1 datagram in it ({other} other datagrams)")
    track = on_map(poses, PhoneMount(f, left, math.radians(look)), Pose2D(x, y, math.radians(deg)))
    if not track:
        raise SystemExit(f"{a.capture}: tracking was never 'normal' in the first session")
    points = [(q.x, q.y) for _, q, ok in track if ok]
    length = sum(math.dist(u, v) for u, v in zip(points, points[1:]))
    cells = [floor.cell(*pt) for pt in points]
    off = sum(1 for r, c in cells if not floor.inside(r, c) or not floor.floor[r, c])
    hit = sum(1 for r, c in cells if floor.inside(r, c) and floor.occupied[r, c])
    seconds = track[-1][0].at - track[0][0].at
    heights = [m.p[1] for m, _, _ in track]
    sessions = len({m.session for m in poses})
    print(f"{len(poses)} poses, {other} other datagrams, {sessions} session(s); drawn: the first session, {len(track)} poses in {seconds:.1f} s ({len(track) / max(seconds, 1e-6):.1f}/s)")
    print(f"tracking: {dict(Counter(m.track for m, _, _ in track))}")
    print(f"track {length:.2f} m; the end is {math.dist(points[0], points[-1]):.2f} m from the start; height {min(heights):+.2f} to {max(heights):+.2f} m")
    print(f"{off} of {len(points)} points ({100 * off / len(points):.0f} %) are not on seen floor; {hit} are on cells in the way")
    out = a.out or a.capture.with_suffix(".png")
    picture = draw.render(
        floor, lines=[("phone track (tracking normal)", draw.BELIEVED, points)],
        marks=[("start", (0, 0, 0), points[0]), ("end", (150, 0, 150), points[-1])],
        title=[a.capture.name, f"start {a.start}; track {length:.1f} m; {off} of {len(points)} points off the seen floor"],
    )  # fmt: skip
    print(draw.save(picture, out))


if __name__ == "__main__":
    main()
