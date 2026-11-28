#!/usr/bin/env python3
"""Make one space for every simulation from one LiDAR scan (issue #32).

    uv run scripts/make-space.py scans/scan.ply --out spaces/space-v1
    uv run medbot --map spaces/space-v1/space-v1.yaml     # the panel shows it; the twin starts in it

It runs the three scripts of docs/mapping.md on the scan, all into one
folder and all in the map's frame:

    scan-to-map.py --cloud   <name>.yaml + .png, <name>.cloud.json + .points.bin
    scan-to-model.py         <name>.model.json   (the clean walls, floor, things)
    scan-to-mesh.py          <name>.mesh.json + .mesh.glb   (the solid scan; --no-mesh leaves it out: it takes a minute)

and writes <name>.space.json (medbot.space) with what the map does not hold:

    start          where Cerber stands: the cell the twin would start on (the allowed cell nearest to map (0, 0),
                   where the phone began the scan), or --start x,y,yaw_deg
    access_point   where the wifi is: the start until somebody measures it, or --access-point x,y
    people         test people for the explore simulation (#30): --people N spread far apart on floor the robot
                   reaches, or --person x,y as many times as wanted
    made_from      the scan's name and SHA-256, when, and the commit of the scripts

The folder shows a real place: keep it out of git (spaces/ is ignored) and
share it as a release asset, as the scan is.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from medbot.app import load_map  # noqa: E402
from medbot.space import load_space, spread_people, write_space  # noqa: E402
from medbot.twin.sim import Twin  # noqa: E402


def pair(text: str, n: int = 2) -> tuple[float, ...]:
    try:
        values = tuple(float(v) for v in text.split(","))
    except ValueError:
        values = ()
    if len(values) != n:
        raise argparse.ArgumentTypeError(f"'{text}': {n} numbers with commas between, as {','.join(['1.5'] * n)}")
    return values


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def commit() -> str | None:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def step(what: str, command: list[str]) -> None:
    print(f"--- {what}: {' '.join(command)}", flush=True)
    done = subprocess.run(command)
    if done.returncode:
        sys.exit(f"make-space: {what} failed (exit {done.returncode})")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("scan", type=Path, help="the LiDAR scan, PLY")
    ap.add_argument("--out", type=Path, required=True, help="the space's folder; its name is the space's name")
    ap.add_argument("--no-mesh", action="store_true", help="leave out the solid scan (scan-to-mesh.py, about a minute)")
    ap.add_argument("--start", type=lambda t: pair(t, 3), help="x,y,yaw_deg: where Cerber starts")
    ap.add_argument("--access-point", type=pair, help="x,y: where the wifi is")
    ap.add_argument("--people", type=int, default=3, help="how many test people to spread (default 3)")
    ap.add_argument("--person", type=pair, action="append", default=[], help="x,y of a test person; given, --people is not used")
    a = ap.parse_args()

    if not a.scan.is_file():
        sys.exit(f"make-space: no scan at {a.scan}")
    name = a.out.name
    a.out.mkdir(parents=True, exist_ok=True)
    stem = a.out / name
    map_file = stem.with_suffix(".yaml")

    step("the map and the cloud", [sys.executable, str(ROOT / "scripts" / "scan-to-map.py"), str(a.scan), "--cloud", "-o", str(stem)])
    step("the clean model", [sys.executable, str(ROOT / "scripts" / "scan-to-model.py"), str(a.scan), "--map", str(map_file)])
    if not a.no_mesh:  # its own heavy tools (open3d), which uv fetches for it alone
        step("the solid scan", ["uv", "run", str(ROOT / "scripts" / "scan-to-mesh.py"), str(a.scan), "--map", str(map_file)])

    floor_map = load_map(map_file)
    twin = Twin(floor_map, start=a.start)
    start = (twin.pose.x, twin.pose.y, a.start[2] if a.start else round(twin.pose.yaw * 180 / 3.141592653589793, 1))
    if a.start and (abs(twin.pose.x - a.start[0]) > 0.05 or abs(twin.pose.y - a.start[1]) > 0.05):
        print(f"start      {a.start[0]:.2f}, {a.start[1]:.2f} is no place for the robot: the nearest allowed cell is taken")
    people = [tuple(p) for p in a.person] if a.person else spread_people(twin, a.people)
    for x, y in people:
        if twin.mask.area_at(*twin.grid.cell(x, y)) != twin.area:
            print(f"warning    the person at {x:.2f}, {y:.2f} is where the robot cannot walk from the start")
    access_point = tuple(a.access_point) if a.access_point else (start[0], start[1])

    made_from = {"scan": a.scan.name, "scan_sha256": sha256(a.scan), "made": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "commit": commit()}
    path = write_space(map_file, name=name, start=start, access_point=access_point, people=people, made_from=made_from)
    space = load_space(map_file)

    s = space["start"]
    print(f"start      {s['x']:.2f}, {s['y']:.2f}, facing {s['yaw_deg']:.0f} deg")
    print(f"wifi       {space['access_point']['x']:.2f}, {space['access_point']['y']:.2f}" + ("" if a.access_point else " (the start: nobody has measured where the access point is)"))
    print(f"people     {len(space['people'])}: " + ", ".join(f"({p['x']:.1f}, {p['y']:.1f})" for p in space["people"]))
    print(f"wrote      {path}")
    print("checked    not checked against the building yet: compare one door and one corner, then set checked_against_building")
    print(f"use        uv run medbot --map {map_file}")


if __name__ == "__main__":
    main()
