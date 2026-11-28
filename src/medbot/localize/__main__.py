"""uv run python -m medbot.localize <tool> ...   (docs/localisation.md)"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_TAGS = Path(__file__).with_name("example-tags.yaml")
DEFAULT_MAP = ROOT / "maps" / "scan-13-19-42.yaml"


def _camera(args):
    from .camera import Camera

    if args.camera:
        return Camera.load(args.camera)
    print("No --camera file: the lens is a guess (70 degrees wide, no distortion). Distances can be 10 % off.", file=sys.stderr)
    return Camera.guess()


def _mount(args):
    from .frames import Mount

    if args.mount:
        return Mount.load(args.mount)
    print("No --mount file: the camera's place on the robot is a guess.", file=sys.stderr)
    return Mount()


def cmd_bench(a) -> int:
    from .bench import Sim, run
    from .tagmap import TagMap

    way = [tuple(float(v) for v in w.split(",")) for w in a.waypoints] if a.waypoints else None
    sim = Sim(seed=a.seed, fps=a.fps, bitrate=a.bitrate)
    res = run(a.map, a.out, sim=sim, waypoints=way, tag_map=TagMap.load(a.tags) if a.tags else None, spacing=a.spacing, max_length=a.max_length)
    print()
    print(f"{'':16}{'':18}{'mean':>8}{'largest':>9}{'at end':>8}   yaw mean")
    for name, n in res["cases"].items():
        for label, key in (("odometry only", "odometry_only"), ("odometry + tags", "with_tags")):
            e = n[key]
            print(f"{name:16}{label:18}{e['mean_m']:7.2f}m{e['max_m']:8.2f}m{e['end_m']:7.2f}m   {e['yaw_mean_deg']:.1f} deg")
    print(f"\npicture: {res['picture']}\nnumbers: {Path(a.out).resolve() / 'bench-run.json'}")
    print("Simulated walk, simulated odometry drift, simulated camera. No picture from the robot was used.")
    return 0


def cmd_sheet(a) -> int:
    from .sheet import save_pages, tag_page
    from .tagmap import TagMap

    if a.tags:
        tm = TagMap.load(a.tags)
        pages = [tag_page(tm.family, t.id, t.size, a.paper, a.dpi, t.note) for t in tm.tags.values()]
    else:
        if not a.ids:
            print("give --tags <tag map> or --ids 0 1 2 ...", file=sys.stderr)
            return 2
        pages = [tag_page(a.family, i, a.size, a.paper, a.dpi) for i in a.ids]
    for p in save_pages(pages, a.out, a.dpi):
        print(p.resolve())
    print(f"{len(pages)} page(s). Print at 100 % and measure the 100 mm bar on each page.")
    return 0


def cmd_board(a) -> int:
    from .sheet import board_page, save_pages

    for p in save_pages([board_page(a.paper, a.dpi)], a.out, a.dpi):
        print(p.resolve())
    print("Print at 100 %, on its side. Measure one square: 35.0 mm. If it is not, give the real size to calibrate with --square.")
    return 0


def cmd_calibrate(a) -> int:
    from .calibrate import calibrate, pick_views, verdict
    from .stream import frames, is_live

    def pics():
        for i, (_, img) in enumerate(frames(a.video, every=a.every, reconnect=False)):
            if is_live(a.video) and i >= a.max_frames:
                return
            yield img

    views, size, seen = pick_views(pics(), a.square)
    print(f"board found in {seen} pictures; {len(views)} different views kept")
    try:
        cam = calibrate(views, size, a.square)
    except ValueError as e:
        print(f"not calibrated: {e}", file=sys.stderr)
        return 1
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    cam.save(a.out)
    print(f"{size[0]}x{size[1]}  fx {cam.fx:.1f}  fy {cam.fy:.1f}  cx {cam.cx:.1f}  cy {cam.cy:.1f}  dist {[round(v, 4) for v in cam.dist]}")
    print(f"{cam.note}; focal length taken as good to {cam.focal_sigma:.1%}")
    for line in verdict(cam):
        print(line)
    print(Path(a.out).resolve())
    return 0


def cmd_mount(a) -> int:
    import cv2

    from .calibrate import mount_from_board, mount_median
    from .frames import Mount
    from .stream import frames

    cam = _camera(a)
    found = []
    for i, (_, img) in enumerate(frames(a.video, every=a.every, reconnect=False)):
        m = mount_from_board(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cam, distance=a.distance, height=a.height, left=a.left, square_m=a.square)
        if m is not None:
            found.append(m)
        if len(found) >= 30 or i > 600:
            break
    if not found:
        print("the calibration board was not found in the pictures", file=sys.stderr)
        return 1
    m = mount_median(found)
    print(f"from {len(found)} pictures:")
    old = Mount.load(a.mount) if a.mount else None
    for k, unit in (("forward", "m"), ("left", "m"), ("height", "m"), ("tilt", "deg"), ("roll", "deg"), ("pan", "deg")):
        was = "" if old is None else f"   (the file says {getattr(old, k):.3f}, difference {getattr(m, k) - getattr(old, k):+.3f})"
        print(f"  {k:8} {getattr(m, k):8.3f} {unit}{was}")
    if a.write:
        m.save(a.write)
        print(Path(a.write).resolve())
    return 0


def cmd_detect(a) -> int:
    from .localizer import Localizer
    from .stream import frames, is_live
    from .tagmap import TagMap

    tm = TagMap.load(a.tags)
    loc = Localizer(tm, _camera(a), _mount(a))
    n = used = 0
    for stamp, img in frames(a.source, every=a.every, latency=a.latency):
        rep = loc.look(img, stamp)
        n += 1
        used += bool(rep.fixes)
        if rep.detections or a.all:
            print(json.dumps(rep.as_dict()), flush=True)
        if a.frames and n >= a.frames:
            break
    kind = "the stream" if is_live(a.source) else "the video"
    print(f"{n} pictures from {kind}, {used} with a usable tag", file=sys.stderr)
    return 0


def cmd_example(a) -> int:
    print(EXAMPLE_TAGS.read_text(), end="")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m medbot.localize", description="The robot's position on the floor map from printed tags and odometry.")
    sub = p.add_subparsers(dest="tool", required=True)

    b = sub.add_parser("bench", help="simulated walk on the scan's map: picture and numbers")
    b.add_argument("--map", default=str(DEFAULT_MAP), help="the floor map's YAML (default: maps/scan-13-19-42.yaml)")
    b.add_argument("--out", default=str(ROOT / "out" / "localize"))
    b.add_argument("--tags", help="a tag map to use, in place of tags the run places by itself")
    b.add_argument("--waypoints", nargs="+", metavar="X,Y", help="walk through these map points")
    b.add_argument("--spacing", type=float, default=3.0, help="metres of walk per tag the run places")
    b.add_argument("--max-length", type=float, default=45.0)
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--fps", type=float, default=5.0)
    b.add_argument("--bitrate", default="2M")
    b.set_defaults(fn=cmd_bench)

    s = sub.add_parser("sheet", help="print tags at true size (PDF or PNG)")
    s.add_argument("--tags", help="a tag map: one page per tag in it")
    s.add_argument("--ids", type=int, nargs="+")
    s.add_argument("--size", type=float, default=0.16, help="side of the black square in metres (with --ids)")
    s.add_argument("--family", default="tag36h11")
    s.add_argument("--paper", default="a4", choices=["a4", "a3", "letter"])
    s.add_argument("--dpi", type=int, default=300)
    s.add_argument("--out", default=str(ROOT / "out" / "localize" / "tags.pdf"))
    s.set_defaults(fn=cmd_sheet)

    c = sub.add_parser("board", help="print the calibration board")
    c.add_argument("--paper", default="a4", choices=["a4", "a3", "letter"])
    c.add_argument("--dpi", type=int, default=300)
    c.add_argument("--out", default=str(ROOT / "out" / "localize" / "board.pdf"))
    c.set_defaults(fn=cmd_board)

    k = sub.add_parser("calibrate", help="camera intrinsics from a video of the board")
    k.add_argument("video", help="a video file, or the stream's address")
    k.add_argument("--out", default=str(ROOT / "out" / "localize" / "camera.yaml"))
    k.add_argument("--square", type=float, help="one square's side in metres, if the print is not 35 mm")
    k.add_argument("--every", type=int, default=3, help="look at every n-th picture")
    k.add_argument("--max-frames", type=int, default=900, help="from a stream: stop after this many pictures")
    k.set_defaults(fn=cmd_calibrate)

    m = sub.add_parser("mount", help="the camera's place on the robot, from the board on a wall")
    m.add_argument("video")
    m.add_argument("--distance", type=float, required=True, help="robot's centre mark to the wall, metres")
    m.add_argument("--height", type=float, required=True, help="board's centre above the floor, metres")
    m.add_argument("--left", type=float, default=0.0, help="board's centre left of the robot's centre line, metres")
    m.add_argument("--camera")
    m.add_argument("--mount", help="a mount file to check against")
    m.add_argument("--write", help="write the result here")
    m.add_argument("--square", type=float)
    m.add_argument("--every", type=int, default=5)
    m.set_defaults(fn=cmd_mount)

    d = sub.add_parser("detect", help="tags in a video or the stream, one JSON line per picture")
    d.add_argument("source", help="a video file, or e.g. rtsp://192.168.2.1:8554/test")
    d.add_argument("--tags", default=str(EXAMPLE_TAGS))
    d.add_argument("--camera")
    d.add_argument("--mount")
    d.add_argument("--every", type=int, default=1)
    d.add_argument("--frames", type=int, default=0, help="stop after this many pictures")
    d.add_argument("--latency", type=float, default=0.2)
    d.add_argument("--all", action="store_true", help="print pictures with no tag too")
    d.set_defaults(fn=cmd_detect)

    e = sub.add_parser("example", help="print the example tag map")
    e.set_defaults(fn=cmd_example)

    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except (FileNotFoundError, ValueError, RuntimeError, OSError) as err:
        print(f"medbot.localize: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
