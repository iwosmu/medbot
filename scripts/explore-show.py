#!/usr/bin/env python3
"""Watch "explore and find a human" in the simulated building: an animated picture.

    uv run scripts/explore-show.py                       # writes nav-local/explore/explore.gif
    uv run scripts/explore-show.py --nearest-first --person 17.5,10.5 --out nav-local/explore/nearest.gif
    uv run scripts/explore-show.py --map nav-local/maps/scan-13-19-42.yaml --start 10.0,5.2 --person none

What the picture shows: dark is not seen yet (the hidden walls are drawn faintly,
the robot does not know them), light is floor the robot has seen, black is wall
it has seen, orange is the edge of what it knows (the frontiers). The blue line is
its route, the green square the start, the red ring the person (filled once found).
Also writes a map-only picture with nav/draw.py (<out-stem>-map.png).

The planner runs on the laptop against a simulated range sensor (medbot.nav.explore_sim),
not Cerber: no physics, a perfect position.
"""

import argparse
import importlib.util
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from medbot.nav import draw as nav_draw
from medbot.nav.explore import FLOOR, WALL, Mission, draw_mission
from medbot.nav.explore_sim import World, run
from medbot.nav.floor import FloorMap
from medbot.nav.pose import Pose2D
from medbot.space import load_space

RES, PX = 0.1, 5  # metres a cell, pixels a cell
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("explore_compare", HERE / "explore-compare.py")
_compare = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_compare)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--space", type=Path, default=None, help="a unified space folder (e.g. spaces/space-v1)")
    p.add_argument("--map", type=Path, default=None, help="a map_server YAML file as the hidden world")
    p.add_argument("--start", default=None, metavar="X,Y", help="start position in metres (required with --map)")
    p.add_argument("--res", type=float, default=RES, help="growing map cell size in metres")
    p.add_argument("--person", default=None, help="x,y of the person in metres; 'none' for nobody (default: space.people or 17.5,10.5)")
    p.add_argument("--nearest-first", action="store_true", help="the baseline: always the nearest frontier")
    p.add_argument("--range", type=float, default=4.0, help="the range sensor's reach, m")
    p.add_argument("--detect-range", type=float, default=3.0, help="the camera's person-detection reach, m")
    p.add_argument("--every", type=int, default=3, help="one frame for this many looks")
    p.add_argument("--out", type=Path, default=Path("nav-local/explore/explore.gif"))
    a = p.parse_args()

    if a.space is not None:
        sp = load_space(a.space)
        home = tuple(float(v) for v in a.start.split(",")) if a.start else (sp.start.x, sp.start.y)
        people = [] if a.person == "none" else ([(p_.x, p_.y) for p_ in sp.people] if a.person is None else [tuple(float(v) for v in a.person.split(","))])
        world = World.from_space(sp, people=people)
    elif a.map is not None:
        if a.start is None:
            p.error("--start X,Y is required with --map")
        home = tuple(float(v) for v in a.start.split(","))
        people = [] if a.person == "none" else ([tuple(float(v) for v in (a.person or "17.5,10.5").split(","))])
        world = World.from_floor_map(FloorMap.load(a.map), people=people)
    else:
        home = tuple(float(v) for v in a.start.split(",")) if a.start else (1.5, 6.0)
        people = [] if a.person == "none" else ([tuple(float(v) for v in (a.person or "17.5,10.5").split(","))])
        world = World(_compare.building(), RES, people=people)

    start = Pose2D(home[0], home[1], 0.0)
    grid = world.empty_grid(a.res)
    mission = Mission(grid, home, budget_s=3600.0, sensor_range=a.range, detect_range=a.detect_range, nearest_first=a.nearest_first)
    rows, cols = grid.cells.shape
    px = max(2, min(PX, 1000 // max(rows, cols)))
    # Downsample/align hidden walls onto grid cells so the faint background matches any map resolution.
    gx = grid.origin[0] + (np.arange(cols) + 0.5) * grid.resolution
    gy = grid.origin[1] + (rows - 1 - np.arange(rows) + 0.5) * grid.resolution
    hidden_walls = world._wall(np.broadcast_to(gx[None, :], (rows, cols)), np.broadcast_to(gy[:, None], (rows, cols)))

    def xy(x: float, y: float) -> tuple[float, float]:
        return (x - grid.origin[0]) / grid.resolution * px, (rows - (y - grid.origin[1]) / grid.resolution) * px

    frames, looks = [], [0]

    def draw(pose: Pose2D, t: float) -> None:
        looks[0] += 1
        if looks[0] % a.every and mission.phase.value != "done":
            return
        cells = mission.grid.cells
        rgb = np.full((rows, cols, 3), (38, 40, 44), dtype=np.uint8)  # not seen
        rgb[hidden_walls] = (58, 60, 66)  # the hidden walls, faint
        rgb[cells == FLOOR] = (226, 228, 230)
        rgb[cells == WALL] = (12, 12, 14)
        rgb[mission.grid.frontier_cells()] = (240, 150, 40)
        img = Image.fromarray(rgb, mode="RGB").resize((cols * px, rows * px), Image.NEAREST)
        d = ImageDraw.Draw(img)
        if len(mission.track) > 1:
            d.line([xy(*q) for q in mission.track], fill=(40, 110, 220), width=2)
        hx, hy = xy(*home)
        d.rectangle([hx - 6, hy - 6, hx + 6, hy + 6], outline=(40, 170, 90), width=3)
        for px_, py_ in people:
            cx, cy = xy(px_, py_)
            found = any(abs(f.x - px_) < 0.5 and abs(f.y - py_) < 0.5 for f in mission.found)
            d.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], outline=(225, 60, 50), width=3, fill=(225, 60, 50) if found else None)
        rx, ry = xy(pose.x, pose.y)
        d.ellipse([rx - 6, ry - 6, rx + 6, ry + 6], fill=(40, 110, 220), outline=(255, 255, 255))
        said = {"explore": "exploring", "return": f"coming back: {mission.reason}", "done": f"back at the start: {mission.reason}"}[mission.phase.value]
        text = f"{t:4.0f} s   {mission.walked_m:5.1f} m walked   {mission.grid.seen_m2:5.0f} m2 seen   {said}"
        d.rectangle([0, 0, cols * px, 22], fill=(20, 20, 22))
        d.text((8, 5), text, fill=(235, 235, 235))
        frames.append(img)

    result = run(world, mission, start, detect_range=a.detect_range, on_look=draw)
    draw(result.end, result.time_s)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    ignore = a.out.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    frames += [frames[-1]] * 25  # hold the last picture
    frames[0].save(a.out, save_all=True, append_images=frames[1:], duration=70, loop=0, optimize=True)
    frames[-1].save(a.out.with_suffix(".png"))
    map_pic = draw_mission(mission, scale=px, note="planner on laptop; simulated sensor, not Cerber")
    map_out = nav_draw.save(map_pic, a.out.with_name(f"{a.out.stem}-map.png"))
    found = f"person found after {mission.found[0].t_s:.0f} s" if mission.found else "nobody found"
    print(f"{a.out} ({len(frames)} frames) and {map_out}: {found}; {result.time_s:.0f} s, {mission.walked_m:.0f} m walked; {mission.reason}")


if __name__ == "__main__":
    main()
