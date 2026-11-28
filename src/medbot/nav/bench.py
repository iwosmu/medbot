"""The bench run: the whole chain against the stand-in robot, on a real floor map.

    uv run python -m medbot.nav.bench                 # every case, at once
    uv run python -m medbot.nav.bench --case clean drift
    uv run python -m medbot.nav.bench --start 10,5.2,180 --goal 4.6,-7.0

Each case starts scripts/fake-robot.py as its own process and talks to it
over loopback UDP only: commands through lite3.Lite3Link and drive.Driver,
poses back in the vendor's report format or in phone pose v1. The stand-in
writes its TRUE pose to a file; the follower never sees it. Each case writes
a picture (map, grown obstacles, plan, the track the follower believed, the
track really walked) and the numbers, under nav-local/bench/ (not in git).

Nothing here can reach the real robot: every address is 127.0.0.1.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import socket
import subprocess
import sys
import time
from pathlib import Path

from ..drive import Driver
from ..files import MB, checked
from ..lite3 import Lite3Link
from . import draw
from .deadreckon import DeadReckoning
from .floor import FloorMap
from .follower import Follower, Limits
from .phone import PhoneListener, PhoneMount
from .planner import GridPlanner
from .pose import MapAnchor, Pose2D
from .reports import ReportListener

ROOT = Path(__file__).resolve().parents[3]
FAKE = ROOT / "scripts" / "fake-robot.py"

# name: (pose source, the stand-in's options, what happens mid-walk, what the case shows)
CASES = {
    "clean": ("reports", [], None, "odometry with no error"),
    "drift": ("reports", ["--drift-scale", "1.03", "--drift-yaw", "1.5", "--noise", "0.01"], None, "odometry 3 % long, 1.5 deg/m heading drift, 1 cm jitter"),
    "teleop": ("reports", [], "teleop", "the driving tab sends a command 8 s into the walk"),
    "stop": ("reports", [], "stop", "the stop route is called 8 s into the walk"),
    "cut": ("reports", ["--reports-cut-after", "8"], None, "the reports stop 8 s into the walk"),
    "guess": ("guess", [], None, "no pose source at all: dead reckoning, allowed for 2 m"),
    "phone": ("phone", ["--phone-scale", "1.005", "--phone-drift-yaw", "0.3", "--phone-mount", "0.15,0,0", "--phone-tilt", "10", "--phone-loss", "6,0.3"],
              None, "phone pose: 0.5 % long, 0.3 deg/m drift, 0.3 s tracking loss every 6 s"),
    "phone-lost": ("phone", ["--phone-mount", "0.15,0,0", "--phone-loss", "9,2"], None, "phone pose: tracking lost for 2 s"),
    "phone-obstacle": ("phone", ["--phone-obstacle", "6,1.6,0"], None, "the phone sees something 1.6 m ahead, 6 s into the walk, and it stays"),
    "phone-passer": ("phone", ["--phone-obstacle", "6,1.6,5"], None, "the phone sees something 1.6 m ahead for 5 s, then the way is free"),
    "phone-reset": ("phone", ["--phone-mount", "0.15,0,0", "--phone-reset-at", "9"], None, "phone pose: the ARKit session restarts mid-walk"),
}  # fmt: skip


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def read_truth(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with checked(path, (".csv",), 64 * MB).open() as f:
        return [{k: float(v) for k, v in row.items()} for row in csv.DictReader(f) if all(v not in (None, "") for v in row.values())]


async def run_case(name: str, floor: FloorMap, planner: GridPlanner, start: Pose2D, goal: tuple[float, float], out: Path) -> dict:
    source_kind, options, event, about = CASES[name]
    allowed, _ = planner.allowed(floor)
    plan = planner.plan(floor, (start.x, start.y), goal)
    numbers: dict = {"case": name, "about": about, "source": source_kind, "start": [start.x, start.y, round(math.degrees(start.yaw), 1)], "goal": list(goal)}
    if not plan.ok:
        return {**numbers, "outcome": "no plan", "reason": f"{plan.reason}: {plan.detail}"}

    truth_file = out / f"{name}-truth.csv"
    truth_file.unlink(missing_ok=True)
    cmd_port = free_port()
    mount = PhoneMount(forward_m=0.15) if "--phone-mount" in options else PhoneMount()
    reports, phone = ReportListener(only_from="127.0.0.1"), PhoneListener(mount, only_from="127.0.0.1")
    report_port, phone_port = await reports.start("127.0.0.1", 0), await phone.start("127.0.0.1", 0)
    args = [sys.executable, str(FAKE), "--port", str(cmd_port), "--no-camera", "--quiet", "--truth-log", str(truth_file),
            "--start", f"{start.x},{start.y},{math.degrees(start.yaw)}", "--odom-start", "3.0,-2.0,65",
            "--reports-to", f"127.0.0.1:{report_port}", "--phone-to", f"127.0.0.1:{phone_port}", *options]  # fmt: skip
    robot = subprocess.Popen(args, stdout=subprocess.DEVNULL)
    link = Lite3Link("127.0.0.1", cmd_port, auto_mode=True)  # full stick as medbot ships it
    driver = Driver(link)
    driver.start()
    tab = object()  # stands for the browser tab that drives
    driver.take(tab)
    try:
        source = {"reports": reports, "phone": phone, "guess": DeadReckoning(driver)}[source_kind]
        for _ in range(100):  # wait for the stand-in's first pose
            if source.latest() is not None and reports.latest() is not None:
                break
            await asyncio.sleep(0.05)
        else:
            return {**numbers, "outcome": "no pose", "reason": "the stand-in robot sent nothing"}
        follower = Follower(driver, source, MapAnchor.at(start, source.latest()), plan.path, limits=Limits())
        walk = asyncio.create_task(follower.run())
        teleop_note = None
        if event:
            await asyncio.sleep(8.0)
            if event == "teleop":
                for _ in range(10):  # the operator holds "turn left" for a second, then lets go
                    driver.command(tab, 0.0, 0.0, 0.5)
                    await asyncio.sleep(0.1)
                driver.command(tab, 0.0, 0.0, 0.0)
                teleop_note = "the tab turned the robot for 1 s, then stopped it"
            else:
                driver.stop()
                teleop_note = "POST /api/stop does exactly this call"
        result = await walk
        ended = time.monotonic()
        await asyncio.sleep(3.0)  # does anything move after the goal is over?
    finally:
        await driver.close()
        robot.terminate()
        robot.wait(5)
        reports.close()
        phone.close()

    truth = read_truth(truth_file)
    t_end = truth[-1]["t"] - (time.monotonic() - ended) if truth else 0.0
    after = [r for r in truth if r["t"] > t_end + 1.0]
    moved_after = math.dist((after[0]["x"], after[0]["y"]), (after[-1]["x"], after[-1]["y"])) if len(after) > 1 else 0.0
    true_track = [(r["x"], r["y"]) for r in truth]
    true_len = sum(math.dist(a, b) for a, b in zip(true_track, true_track[1:]))
    last = truth[-1] if truth else None
    hits = sum(1 for r in truth[::4] if floor.body_hits(r["x"], r["y"], r["yaw"]))
    off_floor = sum(1 for r in truth[::4] if floor.body_hits(r["x"], r["y"], r["yaw"], what="blocked"))
    numbers.update({
        "outcome": result.outcome.value, "reason": result.reason, "event": teleop_note,
        "plan_m": round(plan.length_m, 2), "seconds": round(result.seconds, 1),
        "believed_m": round(result.believed_m, 2), "true_m": round(true_len, 2),
        "believed_error_m": None if result.pose is None else round(math.hypot(result.pose.x - goal[0], result.pose.y - goal[1]), 3),
        "true_error_m": None if last is None else round(math.hypot(last["x"] - goal[0], last["y"] - goal[1]), 3),
        "belief_vs_truth_m": None if last is None or result.pose is None else round(math.hypot(last["x"] - result.pose.x, last["y"] - result.pose.y), 3),
        "true_top_speed": [round(max((abs(r[k]) for r in truth), default=0.0), 3) for k in ("vx", "vy", "w")],
        "true_body_on_occupied_cells": hits, "true_body_off_seen_floor": off_floor,
        "moved_after_the_end_m": round(moved_after, 3),
        "stand_sit_frames": int(last["stand_sit"]) if last else None,
        "report_frames": {f"{size} bytes, code {code}": n for (size, code), n in reports.seen.items()},
        "phone_frames": {"used": phone.received, "dropped": phone.dropped, "sessions": phone.sessions},
    })  # fmt: skip
    picture = draw.render(
        floor, allowed=allowed,
        lines=[("plan", draw.PLAN, plan.path), (f"believed ({source.name})", draw.BELIEVED, [(x, y) for _, x, y, _ in result.track]), ("really walked (the stand-in's truth)", draw.TRUE, true_track)],
        marks=[("start", (0, 0, 0), (start.x, start.y)), ("goal", (150, 0, 150), goal)],
        title=[f"{name}: {about}", f"{result.outcome.value}: {result.reason}",
               f"plan {plan.length_m:.1f} m, walked {true_len:.1f} m in {result.seconds:.0f} s, true error at the end {numbers['true_error_m']} m"],
    )  # fmt: skip
    numbers["picture"] = str(draw.save(picture, out / f"{name}.png"))
    return numbers


async def run(cases: list[str], map_file: Path, start: Pose2D, goal: tuple[float, float], out: Path, margin_m: float) -> list[dict]:
    floor = FloorMap.load(map_file)
    planner = GridPlanner(margin_m=margin_m)
    out.mkdir(parents=True, exist_ok=True)
    results = await asyncio.gather(*(run_case(c, floor, planner, start, goal, out) for c in cases))
    (out / ".gitignore").write_text("*\n")
    (out / "numbers.json").write_text(json.dumps(results, indent=2))
    return results


def main() -> None:
    p = argparse.ArgumentParser(description="Walk the stand-in robot on a floor map, over loopback UDP.")
    p.add_argument("--map", type=Path, default=ROOT / "nav-local" / "maps" / "scan-13-19-42.yaml", help="a map_server YAML file")
    p.add_argument("--start", default="10.0,5.2,180", metavar="X,Y,DEG", help="where the robot stands on the map")
    p.add_argument("--goal", default="4.6,-7.0", metavar="X,Y")
    p.add_argument("--case", nargs="+", default=list(CASES), choices=list(CASES))
    p.add_argument("--margin", type=float, default=0.10, help="room on top of the robot's own radius, metres")
    p.add_argument("--out", type=Path, default=ROOT / "nav-local" / "bench")
    a = p.parse_args()
    sx, sy, sdeg = (float(v) for v in a.start.split(","))
    gx, gy = (float(v) for v in a.goal.split(","))
    results = asyncio.run(run(a.case, a.map, Pose2D(sx, sy, math.radians(sdeg)), (gx, gy), a.out, a.margin))
    for r in results:
        print(f"{r['case']:12s} {r['outcome']:10s} {r.get('reason', '')}")
        if "plan_m" in r:
            print(f"{'':12s} plan {r['plan_m']} m, walked {r['true_m']} m in {r['seconds']} s; at the end: believed {r['believed_error_m']} m from the goal, "
                  f"truly {r['true_error_m']} m; belief off by {r['belief_vs_truth_m']} m; body on occupied cells in {r['true_body_on_occupied_cells']} samples; "
                  f"moved {r['moved_after_the_end_m']} m after the end; stand/sit frames {r['stand_sit_frames']}")  # fmt: skip
            print(f"{'':12s} {r['picture']}")
    print(f"numbers: {a.out / 'numbers.json'}")


if __name__ == "__main__":
    main()
