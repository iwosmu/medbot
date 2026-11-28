"""The bench for real walks (nav/walk.py): medbot itself, its routes, and the stand-in robot.

    uv run python -m medbot.nav.bench_walk                  # every case
    uv run python -m medbot.nav.bench_walk --case arrive stop
    uv run python -m medbot.nav.bench_walk --serve 8011     # the same set-up, left running: open /panel and click

Each case starts scripts/fake-robot.py on loopback and serves the normal medbot app
on loopback with a disposable medic account and an in-process verification inbox.
The HTTP client completes both verification challenges and sends its session cookie
over the walk socket. No SMS provider or external telemetry service is used.

The odometry lines in <file> are made here from the stand-in's TRUE pose (its --truth-log),
in the reader's JSON format, 10 a second, standing; --odom-scale stretches them. The map is
made from fake-phone.py's scan, so the phone places itself; the odometry is placed with
"From the phone" (POST /api/pose/robot/alignment/phone). Then the client does what the
panel does: POST /api/walk/plan, then {"t": "go"} on /ws/walk, pings, and reads the walk's
state until it ends. Pictures and numbers.json go to nav-local/bench-walk/ (not in git).

Nothing here can reach the real robot: every address is 127.0.0.1.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import secrets
import subprocess
import sys
import time
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path

import httpx
import websockets
import uvicorn

from ..app import create_app
from ..fleet_auth import FleetAuth, hash_password
from ..fleet_events import FleetRecorder
from ..lite3 import Lite3Link
from ..phonepose import PhonePose, listen
from .odom import RobotOdom
from .walk import WalkRules

from . import draw
from .bench import FAKE, PLACE_FRAME, ROOT, _script, free_port, place_map, read_truth
from .floor import FloorMap
from .planner import GridPlanner

START = (1.0, 1.0, 0.0)  # in fake-phone.py's room: x, y metres, heading degrees
GOAL = (3.0, 2.0)  # the middle of the room: room for the margin that grows with the walk
FAR_GOAL = (4.6, 2.9)  # near the far corner: the margin refuses it

# name: (the stand-in's options, odometry scale, what the client does mid-walk, what the case shows)
CASES = {
    "arrive": ([], 1.0, None, "plan, Walk here, the robot arrives"),
    "stop": ([], 1.0, "stop", "Stop in the panel 4 s into the walk"),
    "closed": ([], 1.0, "close", "the page that started the walk closes 4 s into the walk"),
    "stale": (["--phone-cut-after", "4"], 1.0, None, "the phone goes silent 4 s into the walk"),
    "diverge": ([], 1.35, None, "the odometry reads 35 % long: the two positions grow apart"),
    "depth": (["--phone-front-cut-after", "4"], 1.0, None, "the phone's depth reading becomes null 4 s into the walk"),
    "passer": (["--phone-obstacle", "4,0.9,4"], 1.0, None, "something 0.9 m ahead for 4 s, then the way is free"),
    "far": ([], 1.0, None, "a goal near the far corner: the margin for the positions' scale refuses it"),
    "off": ([], 1.0, None, "medbot without --allow-walk: the plan is refused and says how to switch it on"),
}  # fmt: skip


async def feed_odometry(truth: Path, out: Path, scale: float, stop: asyncio.Event) -> None:
    """Odometry lines from the stand-in's true pose, as onboard/jetson_odom_reader.py prints them."""
    n, origin = 0, None
    with out.open("a") as f:
        while not stop.is_set():
            rows = read_truth(truth)
            if rows:
                r = rows[-1]
                if origin is None:
                    origin = (r["x"], r["y"])
                n += 8
                x, y = scale * (r["x"] - origin[0]), scale * (r["y"] - origin[1])
                f.write(json.dumps({"n": n, "st": 100 + n / 80, "x": round(x, 4), "y": round(y, 4), "z": 0.32, "yaw": round(r["yaw"], 4)}) + "\n")
                f.flush()
            await asyncio.sleep(0.1)


@asynccontextmanager
async def bench_client(cmd_port, phone_port, port, yaml_file, case_dir, odom_file, *, allow_walk, interactive=False):
    """Start one loopback stand-in with independent credentials and complete its two challenges."""
    inbox = _script("bench_local_preview", "preview_fleet.py").TerminalInbox()
    password = secrets.token_urlsafe(18)
    auth = FleetAuth("medic", hash_password(password), "12025550143", inbox)
    app = create_app(
        Lite3Link("127.0.0.1", cmd_port), "", port, spawn_video=False, map_file=yaml_file,
        data_dir=case_dir / "data", phone=PhonePose(listen(f"127.0.0.1:{phone_port}")),
        robot=RobotOdom(str(odom_file)), auth=auth, recorder=FleetRecorder(case_dir / "events.sqlite"),
        walk_rules=WalkRules(allowed=allow_walk),
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    # Several benchmarks run concurrently. The enclosing process owns signal handling.
    server.capture_signals = nullcontext
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(15):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("The stand-in station did not start")
                await asyncio.sleep(0.05)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0, trust_env=False) as http:
            login = {"username": "medic", "password": password}
            for start, body, verify in (
                ("/api/auth/login", login, "/api/auth/login/verify"),
                ("/api/auth/robots/cerber/challenge", {}, "/api/auth/robots/cerber/verify"),
            ):
                (await http.post(start, json=body)).raise_for_status()
                (await http.post(verify, json={"code": inbox.pending[1]})).raise_for_status()
            if interactive:
                print(f"Bench username: medic\nBench password: {password}\nVerification codes appear in this terminal.", flush=True)
            yield http
    finally:
        server.should_exit = True
        await task


async def run_case(name: str, yaml_file: Path, to_map, out: Path) -> dict:
    options, odom_scale, event, about = CASES[name]
    numbers: dict = {"case": name, "about": about}
    case_dir = out / name
    case_dir.mkdir(parents=True, exist_ok=True)
    truth, odom_file = case_dir / "truth.csv", case_dir / "odom.jsonl"
    for f in (truth, odom_file):
        f.unlink(missing_ok=True)
    cmd_port, phone_port, http_port = free_port(), free_port(), free_port()
    fake = subprocess.Popen([sys.executable, str(FAKE), "--port", str(cmd_port), "--no-camera", "--quiet", "--truth-log", str(truth),
                             "--start", ",".join(str(v) for v in START), "--phone-to", f"127.0.0.1:{phone_port}",
                             "--phone-place", PLACE_FRAME, "--phone-front-free", "6", *options], stdout=subprocess.DEVNULL)  # fmt: skip
    stop_feed = asyncio.Event()
    feeder = asyncio.create_task(feed_odometry(truth, odom_file, odom_scale, stop_feed))
    states: list[dict] = []
    try:
        async with bench_client(cmd_port, phone_port, http_port, yaml_file, case_dir, odom_file, allow_walk=name != "off") as http:
            for _ in range(150):  # medbot up, the phone placed by itself, the odometry fresh
                try:
                    pose = (await http.get("/api/pose")).json()
                    if pose["phone"] and pose["phone"]["placed_by"] and pose["robot"] and pose["robot"]["state"] == "fresh":
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
            else:
                return {**numbers, "outcome": "not ready", "reason": "medbot, the phone or the odometry did not come up"}
            r = await http.post("/api/pose/robot/alignment/phone")
            numbers["odometry_placed"] = r.status_code == 200
            goal = to_map(*(FAR_GOAL if name == "far" else GOAL))
            numbers["goal"] = [round(goal.x, 3), round(goal.y, 3)]
            r = await http.post("/api/walk/plan", json={"x": goal.x, "y": goal.y})
            if r.status_code != 200:
                return {**numbers, "outcome": "refused", "reason": r.json().get("detail"), "status": r.status_code}
            plan = r.json()["walk"]["plan"]
            numbers["plan_m"] = plan["length_m"]
            cookie = http.build_request("GET", "/api/walk").headers["Cookie"]
            async with websockets.connect(f"ws://127.0.0.1:{http_port}/ws/walk", additional_headers={"Cookie": cookie}, proxy=None) as ws:
                await ws.send(json.dumps({"t": "go", "id": plan["id"]}))
                t0, said, closed = time.monotonic(), False, False
                last_ping = 0.0
                while True:
                    try:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 1.0))
                    except asyncio.TimeoutError:
                        m = None
                    now = time.monotonic()
                    if m and m.get("t") == "refused":
                        return {**numbers, "outcome": "refused at go", "reason": m["reason"]}
                    if m and m.get("t") == "walk":
                        states.append({"t": round(now - t0, 2), "state": m["state"], "progress": m["progress"], "check": m["check"]})
                        if m["state"] == "ended":
                            break
                    if now - last_ping > 0.5:
                        await ws.send(json.dumps({"t": "ping"}))
                        last_ping = now
                    if event and not said and now - t0 > 4.0:
                        said = True
                        if event == "stop":
                            await ws.send(json.dumps({"t": "stop"}))
                        else:
                            await ws.close()
                            closed = True
                            break
                    if now - t0 > 90:
                        break
            if closed:
                for _ in range(50):
                    w = (await http.get("/api/walk")).json()["walk"]
                    if w["state"] == "ended":
                        break
                    await asyncio.sleep(0.1)
            ended = time.monotonic()
            result = (await http.get("/api/walk")).json()["walk"]["result"]
            await asyncio.sleep(3.0)  # does anything move after the walk ended?
            log = (await http.get("/api/events?limit=200")).json()["events"]
    finally:
        stop_feed.set()
        await feeder
        fake.terminate()
        try:
            fake.wait(10)
        except subprocess.TimeoutExpired:
            fake.kill()
            fake.wait()

    rows = read_truth(truth)
    track = [to_map(r["x"], r["y"], r["yaw"]) for r in rows]
    t_end = rows[-1]["t"] - (time.monotonic() - ended) if rows else 0.0
    after = [to_map(r["x"], r["y"]) for r in rows if r["t"] > t_end + 1.0]
    last = track[-1] if track else None
    walk_log = [e for e in log if str(e["kind"]).startswith("walk.")]
    numbers.update({
        "outcome": result and result["outcome"], "reason": result and result["reason"], "seconds": result and result["seconds"],
        "true_m": round(sum(math.dist((a.x, a.y), (b.x, b.y)) for a, b in zip(track, track[1:])), 2),
        "true_to_goal_m": None if last is None else round(math.hypot(last.x - goal.x, last.y - goal.y), 3),
        "moved_after_the_end_m": round(math.dist((after[0].x, after[0].y), (after[-1].x, after[-1].y)), 3) if len(after) > 1 else 0.0,
        "true_top_speed": [round(max((abs(r[k]) for r in rows), default=0.0), 3) for k in ("vx", "vy", "w")],
        "stand_sit_frames": int(rows[-1]["stand_sit"]) if rows else None,
        "largest_gap_m": max((s["check"]["gap_m"] for s in states if s["check"]), default=None),
        "mission_log": [[e["kind"], {k: v for k, v in e["data"].items() if k in ("outcome", "reason", "source", "length_m")}] for e in walk_log],
    })  # fmt: skip
    floor = FloorMap.load(yaml_file)
    picture = draw.render(floor, allowed=GridPlanner().allowed(floor)[0],
                          lines=[("plan", draw.PLAN, [tuple(p) for p in plan["path"]]), ("really walked (the stand-in's truth)", draw.TRUE, [(p.x, p.y) for p in track])],
                          marks=[("goal", (150, 0, 150), (goal.x, goal.y))],
                          title=[f"{name}: {about}", f"{numbers['outcome']}: {numbers['reason']}", f"plan {plan['length_m']} m, walked {numbers['true_m']} m, {numbers['true_to_goal_m']} m from the goal at the end"])  # fmt: skip
    numbers["picture"] = str(draw.save(picture, out / f"{name}.png"))
    return numbers


async def serve(port: int, out: Path, seconds: float, odom_scale: float = 1.0) -> None:
    """The arrive case's set-up, left running for a person at the panel: http://127.0.0.1:PORT/panel."""
    yaml_file, _ = place_map(out / "place")
    case_dir = out / "serve"
    case_dir.mkdir(parents=True, exist_ok=True)
    truth, odom_file = case_dir / "truth.csv", case_dir / "odom.jsonl"
    for f in (truth, odom_file):
        f.unlink(missing_ok=True)
    cmd_port, phone_port = free_port(), free_port()
    fake = subprocess.Popen([sys.executable, str(FAKE), "--port", str(cmd_port), "--no-camera", "--quiet", "--truth-log", str(truth),
                             "--start", ",".join(str(v) for v in START), "--phone-to", f"127.0.0.1:{phone_port}",
                             "--phone-place", PLACE_FRAME, "--phone-front-free", "6"], stdout=subprocess.DEVNULL)  # fmt: skip
    stop_feed = asyncio.Event()
    feeder = asyncio.create_task(feed_odometry(truth, odom_file, odom_scale, stop_feed))
    try:
        async with bench_client(cmd_port, phone_port, port, yaml_file, case_dir, odom_file, allow_walk=True, interactive=True) as http:
            for _ in range(150):
                try:
                    pose = (await http.get("/api/pose")).json()
                    if pose["phone"] and pose["phone"]["placed_by"] and pose["robot"] and pose["robot"]["state"] == "fresh":
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
            await http.post("/api/pose/robot/alignment/phone")
            print(f"bench_walk: sign in at http://127.0.0.1:{port}/, verify Cerber, then open /panel", flush=True)
            await asyncio.sleep(seconds)
    finally:
        stop_feed.set()
        await feeder
        fake.terminate()
        fake.wait(10)


async def run(cases: list[str], out: Path) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    (out / ".gitignore").write_text("*\n")
    yaml_file, to_map = place_map(out / "place")
    results = await asyncio.gather(*(run_case(c, yaml_file, to_map, out) for c in cases))
    (out / "numbers.json").write_text(json.dumps(results, indent=2))
    return list(results)


def main() -> None:
    p = argparse.ArgumentParser(description="Real walks through medbot's routes, against the stand-in robot, on loopback.")
    p.add_argument("--case", nargs="+", default=list(CASES), choices=list(CASES))
    p.add_argument("--out", type=Path, default=ROOT / "nav-local" / "bench-walk")
    p.add_argument("--serve", type=int, metavar="PORT", help="set up the arrive case and leave it running for the browser")
    p.add_argument("--seconds", type=float, default=1800, help="with --serve: how long")
    p.add_argument("--odom-scale", type=float, default=1.0, help="with --serve: the odometry reads this much of the true distance")
    a = p.parse_args()
    if a.serve:
        asyncio.run(serve(a.serve, a.out, a.seconds, a.odom_scale))
        return
    for r in asyncio.run(run(a.case, a.out)):
        print(f"{r['case']:8s} {str(r.get('outcome')):10s} {r.get('reason')}")
        if "true_m" in r:
            print(f"{'':8s} plan {r.get('plan_m')} m, walked {r['true_m']} m in {r.get('seconds')} s, {r['true_to_goal_m']} m from the goal; "
                  f"moved {r['moved_after_the_end_m']} m after the end; top speed {r['true_top_speed']}; largest gap {r['largest_gap_m']}; stand/sit {r['stand_sit_frames']}")  # fmt: skip
    print(f"numbers: {a.out / 'numbers.json'}")


if __name__ == "__main__":
    main()
