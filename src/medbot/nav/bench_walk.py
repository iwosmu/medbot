"""The bench for real walks (nav/walk.py): medbot itself, its routes, and the stand-in robot.

    uv run python -m medbot.nav.bench_walk                  # every case
    uv run python -m medbot.nav.bench_walk --case arrive stop
    uv run python -m medbot.nav.bench_walk --serve 8011     # the same set-up, left running: open /panel and click
    uv run python -m medbot.nav.bench_walk --case search search-empty [--picture a-recorded-camera-frame.jpg]
    uv run python -m medbot.nav.bench_walk --case lead lead-alone lead-stop

Each case starts two processes on loopback only: scripts/fake-robot.py (the stand-in: it
walks on the commands it gets and sends phone pose v1 in a saved place) and medbot itself,
as an operator would start it:

    medbot --direct-insecure --host 127.0.0.1 --cmd-port <the stand-in's> --no-video --map bench-place.yaml
           --phone-pose 127.0.0.1:<port> --robot-odom <file> --allow-walk --port <port> --data-dir <case's>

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
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import websockets

from . import draw
from .bench import FAKE, PLACE_FRAME, ROOT, free_port, place_map, read_truth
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
    "stale": (["--phone-cut-after", "4"], 1.0, None, "the phone goes silent 4 s into the walk: held 2.5 s (--walk-hold-s), then the walk ends"),
    "gap": (["--phone-cut-after", "3", "--phone-cut-for", "1"], 1.0, None, "the phone is silent for 1 s, 3 s into the walk (a link gap): the walk holds, then goes on"),
    "diverge": (["--phone-drift-yaw", "60"], 1.0, None, "the phone's heading drifts 60 deg a metre: the two positions drift apart from the walk's start"),
    "odom": (["--phone-drift-yaw", "60"], 1.0, None, "--walk-pose odom: the same phone as diverge; the walk walks on the odometry and only warns"),
    "short": ([], 0.7, None, "the odometry reads 30 % short (as on Cerber, 2026-11-29): the walk arrives, and says the odometry's scale"),
    "jump": (["--phone-jump-at", "3,0,0.25"], 1.0, None, "the phone's position jumps 0.25 m sideways 3 s into the walk (a relocalisation)"),
    "depth": (["--phone-front-cut-after", "4"], 1.0, None, "the phone's depth reading becomes null 4 s into the walk"),
    "passer": (["--phone-obstacle", "4,1.3,3"], 1.0, None, "something 1.3 m ahead for 3 s, then the way is free"),
    "far": ([], 1.0, None, "a goal near the far corner: the margin for the positions' scale refuses it"),
    "off": ([], 1.0, None, "medbot without --allow-walk: the plan is refused and says how to switch it on"),
    # A real search (search/real.py): legs of real walks, the person detector on a recorded camera picture (--search-camera).
    "search": ([], 1.0, None, "Search: legs of real walks, the detector on a recorded picture with a person: the find, the report, back to the start"),
    "search-empty": ([], 1.0, None, "Search: a recorded picture with nobody in it: every viewpoint in legs, then back to the start"),
    # Lead to safety (lead/real.py): legs of real walks to the exit in a places file beside the map, turns on the spot to
    # look back, the person detector on a recorded picture (--lead-camera). Legs of 1 m, so the small room has three.
    "lead": ([], 1.0, None, "Lead to safety: a recorded picture with a person in it (the person follows): legs, turns, looks, at the exit"),
    "lead-alone": ([], 1.0, None, "Lead to safety: a recorded picture with nobody in it: waiting, person not following, then End"),
    "lead-stop": ([], 1.0, "stop", "Lead to safety: POST /api/lead/stop during the first turn to look back"),
}  # fmt: skip
PEOPLE = ROOT / "tests" / "fixtures" / "people"
PICTURES = {"search": PEOPLE / "lying-08.jpg", "search-empty": PEOPLE / "none-05.jpg",
            "lead": PEOPLE / "lying-08.jpg", "lead-alone": PEOPLE / "none-05.jpg", "lead-stop": PEOPLE / "lying-08.jpg"}  # fmt: skip
EXIT = (4.6, 2.9)  # the bench's exit: near the far corner of fake-phone.py's room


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


async def ready(http: httpx.AsyncClient, medbot: subprocess.Popen, log_file: Path | None, seconds: float = 15.0) -> str | None:
    """None when medbot answers, the phone is placed by itself and the odometry is fresh. Else why not, in words:
    a medbot that exited says so at once, with the last line of its log (a taken port, say)."""
    why, end = "medbot did not answer", time.monotonic() + seconds
    while time.monotonic() < end:
        if medbot.poll() is not None:
            lines = log_file.read_text(errors="replace").strip().splitlines() if log_file is not None and log_file.exists() else []
            return f"medbot exited with code {medbot.returncode}" + (f": {lines[-1]}" if lines else "")
        try:
            pose = (await http.get("/api/pose")).json()
            if not (pose["phone"] and pose["phone"]["placed_by"]):
                why = "the phone did not place itself"
            elif not (pose["robot"] and pose["robot"]["state"] == "fresh"):
                why = "the odometry is not fresh"
            else:
                return None
        except httpx.HTTPError:
            pass
        await asyncio.sleep(0.1)
    return f"{why} after {seconds:.0f} s"


async def run_case(name: str, yaml_file: Path, to_map, out: Path, picture: Path | None = None) -> dict:
    if name.startswith("lead"):
        return await run_lead_case(name, yaml_file, to_map, out, PICTURES[name])
    if name.startswith("search"):
        return await run_search_case(name, yaml_file, to_map, out, picture if (picture and name == "search") else PICTURES[name])
    options, odom_scale, event, about = CASES[name]
    numbers: dict = {"case": name, "about": about}
    case_dir = out / name
    case_dir.mkdir(parents=True, exist_ok=True)
    truth, odom_file = case_dir / "truth.csv", case_dir / "odom.jsonl"
    for f in (truth, odom_file):
        f.unlink(missing_ok=True)
    cmd_port, phone_port, http_port = free_port(), free_port(), free_port(socket.SOCK_STREAM)  # the page is TCP
    fake = subprocess.Popen([sys.executable, str(FAKE), "--port", str(cmd_port), "--no-camera", "--quiet", "--truth-log", str(truth),
                             "--start", ",".join(str(v) for v in START), "--phone-to", f"127.0.0.1:{phone_port}",
                             "--phone-place", PLACE_FRAME, "--phone-front-free", "6", *options], stdout=subprocess.DEVNULL)  # fmt: skip
    medbot_args = [sys.executable, "-m", "medbot", "--direct-insecure", "--host", "127.0.0.1", "--cmd-port", str(cmd_port), "--no-video", "--port", str(http_port),
                   "--map", str(yaml_file), "--data-dir", str(case_dir / "data"), "--phone-pose", f"127.0.0.1:{phone_port}",
                   "--robot-odom", str(odom_file)] + ([] if name == "off" else ["--allow-walk"]) + (["--walk-pose", "odom"] if name == "odom" else [])  # fmt: skip
    medbot = subprocess.Popen(medbot_args, stdout=subprocess.DEVNULL, stderr=open(case_dir / "medbot.log", "w"), cwd=ROOT)
    stop_feed = asyncio.Event()
    feeder = asyncio.create_task(feed_odometry(truth, odom_file, odom_scale, stop_feed))
    base = f"http://127.0.0.1:{http_port}"
    states: list[dict] = []
    try:
        async with httpx.AsyncClient(base_url=base, timeout=5.0) as http:
            why = await ready(http, medbot, case_dir / "medbot.log")
            if why:
                return {**numbers, "outcome": "not ready", "reason": why}
            r = await http.post("/api/pose/robot/alignment/phone")
            numbers["odometry_placed"] = r.status_code == 200
            goal = to_map(*(FAR_GOAL if name == "far" else GOAL))
            numbers["goal"] = [round(goal.x, 3), round(goal.y, 3)]
            r = await http.post("/api/walk/plan", json={"x": goal.x, "y": goal.y})
            if r.status_code != 200:
                return {**numbers, "outcome": "refused", "reason": r.json().get("detail"), "status": r.status_code}
            plan = r.json()["walk"]["plan"]
            numbers["plan_m"] = plan["length_m"]
            async with websockets.connect(f"ws://127.0.0.1:{http_port}/ws/walk") as ws:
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
        medbot.terminate()
        fake.terminate()
        for p in (medbot, fake):
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()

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
        "mission_log": [[e["kind"], {k: v for k, v in e["data"].items() if k in ("outcome", "reason", "source", "length_m", "percent", "suggest", "gap_m")}] for e in walk_log],
    })  # fmt: skip
    floor = FloorMap.load(yaml_file)
    picture = draw.render(floor, allowed=GridPlanner().allowed(floor)[0],
                          lines=[("plan", draw.PLAN, [tuple(p) for p in plan["path"]]), ("really walked (the stand-in's truth)", draw.TRUE, [(p.x, p.y) for p in track])],
                          marks=[("goal", (150, 0, 150), (goal.x, goal.y))],
                          title=[f"{name}: {about}", f"{numbers['outcome']}: {numbers['reason']}", f"plan {plan['length_m']} m, walked {numbers['true_m']} m, {numbers['true_to_goal_m']} m from the goal at the end"])  # fmt: skip
    numbers["picture"] = str(draw.save(picture, out / f"{name}.png"))
    return numbers


async def run_search_case(name: str, yaml_file: Path, to_map, out: Path, picture: Path) -> dict:
    """A real search (search/real.py) through medbot's routes, as the panel would run it, on the stand-in robot.

    medbot gets --allow-walk --allow-search and --search-camera <a picture>: the detector reads that picture as
    if the camera showed it the whole time. Then: POST /api/search/plan (the confirm), {"t": "search"} on
    /ws/walk, pings, until GET /api/search says done or stopped.
    """
    about = CASES[name][3]
    numbers: dict = {"case": name, "about": about, "picture": str(picture)}
    case_dir = out / name
    case_dir.mkdir(parents=True, exist_ok=True)
    truth, odom_file = case_dir / "truth.csv", case_dir / "odom.jsonl"
    for f in (truth, odom_file):
        f.unlink(missing_ok=True)
    cmd_port, phone_port, http_port = free_port(), free_port(), free_port(socket.SOCK_STREAM)  # the page is TCP
    fake = subprocess.Popen([sys.executable, str(FAKE), "--port", str(cmd_port), "--no-camera", "--quiet", "--truth-log", str(truth),
                             "--start", ",".join(str(v) for v in START), "--phone-to", f"127.0.0.1:{phone_port}",
                             "--phone-place", PLACE_FRAME, "--phone-front-free", "6"], stdout=subprocess.DEVNULL)  # fmt: skip
    medbot = subprocess.Popen([sys.executable, "-m", "medbot", "--direct-insecure", "--host", "127.0.0.1", "--cmd-port", str(cmd_port), "--no-video", "--port", str(http_port),
                               "--map", str(yaml_file), "--data-dir", str(case_dir / "data"), "--phone-pose", f"127.0.0.1:{phone_port}",
                               "--robot-odom", str(odom_file), "--allow-walk", "--allow-search", "--search-camera", str(picture)],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=open(case_dir / "medbot.log", "w"))  # fmt: skip
    stop_feed = asyncio.Event()
    feeder = asyncio.create_task(feed_odometry(truth, odom_file, 1.0, stop_feed))
    plan, result, log = None, None, []
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{http_port}", timeout=30.0) as http:
            why = await ready(http, medbot, case_dir / "medbot.log")
            if why:
                return {**numbers, "outcome": "not ready", "reason": why}
            numbers["odometry_placed"] = (await http.post("/api/pose/robot/alignment/phone")).status_code == 200
            r = await http.post("/api/search/plan")
            if r.status_code != 200:
                return {**numbers, "outcome": "refused", "reason": r.json().get("detail"), "status": r.status_code}
            plan = r.json()["search"]["plan"]
            numbers.update({"viewpoints": plan["points"], "covered": plan["covered"]})
            async with websockets.connect(f"ws://127.0.0.1:{http_port}/ws/walk") as ws:
                await ws.send(json.dumps({"t": "search", "id": plan["id"]}))
                t0 = last_ping = last_poll = time.monotonic()
                while time.monotonic() - t0 < 300:
                    try:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 0.5))
                    except asyncio.TimeoutError:
                        m = None
                    now = time.monotonic()
                    if m and m.get("t") == "refused":
                        return {**numbers, "outcome": "refused at the start", "reason": m["reason"]}
                    if now - last_ping > 0.5:
                        await ws.send(json.dumps({"t": "ping"}))
                        last_ping = now
                    if now - last_poll > 0.5:
                        last_poll = now
                        result = (await http.get("/api/search")).json()["search"]
                        if result["state"] in ("done", "stopped"):
                            break
            ended = time.monotonic()
            await asyncio.sleep(3.0)  # does anything move after the search ended?
            result = (await http.get("/api/search")).json()["search"]
            log = (await http.get("/api/events?limit=1000")).json()["events"]
            incidents = (await http.get("/api/incidents")).json()["incidents"]
    finally:
        stop_feed.set()
        await feeder
        medbot.terminate()
        fake.terminate()
        for p in (medbot, fake):
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()

    rows = read_truth(truth)
    track = [to_map(r["x"], r["y"], r["yaw"]) for r in rows]
    t_end = rows[-1]["t"] - (time.monotonic() - ended) if rows else 0.0
    after = [to_map(r["x"], r["y"]) for r in rows if r["t"] > t_end + 1.0]
    start = plan["start"]
    last = track[-1] if track else None
    numbers.update({
        "outcome": result["state"], "reason": result["reason"], "seconds": result["seconds"], "legs": result["legs"], "looks": result["looks"],
        "detector_ms": result["detector_ms"], "skipped": result["skipped"], "find": result["find"], "reported": result["reported"], "return_to": result["return_to"],
        "true_m": round(sum(math.dist((a.x, a.y), (b.x, b.y)) for a, b in zip(track, track[1:])), 2),
        "true_back_to_start_m": None if last is None else round(math.hypot(last.x - start["x"], last.y - start["y"]), 3),
        "moved_after_the_end_m": round(math.dist((after[0].x, after[0].y), (after[-1].x, after[-1].y)), 3) if len(after) > 1 else 0.0,
        "true_top_speed": [round(max((abs(r[k]) for r in rows), default=0.0), 3) for k in ("vx", "vy", "w")],
        "incidents": [{k: i.get(k) for k in ("type", "name", "x", "y", "radius")} for i in incidents],
        "mission_log": [[e["kind"], {k: v for k, v in e["data"].items() if k in ("outcome", "reason", "source", "length_m", "viewpoints", "radius", "how", "to")}]
                        for e in log if str(e["kind"]).startswith(("walk.", "search."))],
    })  # fmt: skip
    floor = FloorMap.load(yaml_file)
    legs = [e["data"] for e in log if e["kind"] == "walk.planned"]
    marks = [(f"viewpoint {i + 1}", (150, 0, 150), tuple(p)) for i, p in enumerate(plan["points"])] + [("start", (0, 120, 0), (start["x"], start["y"]))]
    if result["find"]:
        marks.append(("the find (from the recorded picture: not a real place)", (200, 80, 0), (result["find"]["x"], result["find"]["y"])))
    picture_out = draw.render(floor, allowed=GridPlanner().allowed(floor)[0],
                              lines=[("leg goals", draw.PLAN, [(d["x"], d["y"]) for d in legs]), ("really walked (the stand-in's truth)", draw.TRUE, [(p.x, p.y) for p in track])],
                              marks=marks,
                              title=[f"{name}: {about}", f"{numbers['outcome']}: {numbers['reason'] or 'all viewpoints'}; {numbers['legs']} legs, {numbers['looks']} pictures looked at",
                                     f"walked {numbers['true_m']} m, {numbers['true_back_to_start_m']} m from the start at the end"])  # fmt: skip
    numbers["drawing"] = str(draw.save(picture_out, out / f"{name}.png"))
    return numbers


async def run_lead_case(name: str, yaml_file: Path, to_map, out: Path, picture: Path) -> dict:
    """A real lead to safety (lead/real.py) through medbot's routes, as the panel would run it, on the stand-in robot.

    A places file beside the map holds one exit (EXIT). medbot gets --allow-walk --allow-lead, legs of 1 m, a wait of
    4 s and --lead-camera <a picture>: the detector reads that picture as if the camera showed it the whole time. The
    stand-in's depth reading is 3 m ("front"), so a person in the middle of the picture is 3 m away. Then: POST
    /api/lead/plan (the confirm), {"t": "lead"} on /ws/walk, pings, until GET /api/lead says at_exit or ended.
    """
    about, event = CASES[name][3], CASES[name][2]
    numbers: dict = {"case": name, "about": about, "picture": str(picture)}
    case_dir = out / name
    case_dir.mkdir(parents=True, exist_ok=True)
    truth, odom_file = case_dir / "truth.csv", case_dir / "odom.jsonl"
    for f in (truth, odom_file):
        f.unlink(missing_ok=True)
    places = yaml_file.with_name(yaml_file.stem + ".places.json")
    places.write_text(json.dumps({"schema": "medbot.places/1", "places": [
        {"id": "bench-exit", "kind": "exit", "name": "Bench exit", "x": EXIT[0], "y": EXIT[1], "note": "the bench's stand-in exit", "source": "bench"}]}))  # fmt: skip
    cmd_port, phone_port, http_port = free_port(), free_port(), free_port(socket.SOCK_STREAM)  # the page is TCP
    fake = subprocess.Popen([sys.executable, str(FAKE), "--port", str(cmd_port), "--no-camera", "--quiet", "--truth-log", str(truth),
                             "--start", ",".join(str(v) for v in START), "--phone-to", f"127.0.0.1:{phone_port}",
                             "--phone-place", PLACE_FRAME, "--phone-front-free", "3"], stdout=subprocess.DEVNULL)  # fmt: skip
    medbot = subprocess.Popen([sys.executable, "-m", "medbot", "--direct-insecure", "--host", "127.0.0.1", "--cmd-port", str(cmd_port), "--no-video", "--port", str(http_port),
                               "--map", str(yaml_file), "--data-dir", str(case_dir / "data"), "--phone-pose", f"127.0.0.1:{phone_port}",
                               "--robot-odom", str(odom_file), "--allow-walk", "--allow-lead", "--lead-leg-m", "1.0", "--lead-wait-s", "4",
                               "--lead-camera", str(picture)],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=open(case_dir / "medbot.log", "w"))  # fmt: skip
    stop_feed = asyncio.Event()
    feeder = asyncio.create_task(feed_odometry(truth, odom_file, 1.0, stop_feed))
    plan, result, log, states, pressed = None, None, [], [], []
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{http_port}", timeout=30.0) as http:
            why = await ready(http, medbot, case_dir / "medbot.log")
            if why:
                return {**numbers, "outcome": "not ready", "reason": why}
            numbers["odometry_placed"] = (await http.post("/api/pose/robot/alignment/phone")).status_code == 200
            r = await http.post("/api/lead/plan")
            if r.status_code != 200:
                return {**numbers, "outcome": "refused", "reason": r.json().get("detail"), "status": r.status_code}
            plan = r.json()["walk"]["lead"]
            numbers.update({"exit": plan["exit"]["name"], "length_m": plan["length_m"], "walk_m": plan["walk_m"], "legs_planned": plan["legs"]})
            async with websockets.connect(f"ws://127.0.0.1:{http_port}/ws/walk") as ws:
                await ws.send(json.dumps({"t": "lead", "id": plan["id"]}))
                t0 = last_ping = last_poll = time.monotonic()
                while time.monotonic() - t0 < 300:
                    try:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 0.2))
                    except asyncio.TimeoutError:
                        m = None
                    now = time.monotonic()
                    if m and m.get("t") == "refused":
                        return {**numbers, "outcome": "refused at the start", "reason": m["reason"]}
                    if now - last_ping > 0.5:
                        await ws.send(json.dumps({"t": "ping"}))
                        last_ping = now
                    if now - last_poll > 0.2:
                        last_poll = now
                        result = (await http.get("/api/lead")).json()["lead"]
                        if not states or states[-1][0] != result["state"]:
                            states.append((result["state"], round(now - t0, 1)))
                        if event == "stop" and result["state"] == "turning" and not pressed:
                            await asyncio.sleep(0.5)  # the turn is under way
                            pressed.append(("stop", (await http.post("/api/lead/stop")).json()["stopped"]))
                        if name == "lead-alone" and result["state"] == "not_following" and not pressed:
                            pressed.append(("end", (await http.post("/api/lead/do", json={"do": "end"})).status_code))
                        if result["state"] in ("at_exit", "ended"):
                            break
            ended = time.monotonic()
            await asyncio.sleep(3.0)  # does anything move after the lead ended?
            result = (await http.get("/api/lead")).json()["lead"]
            log = (await http.get("/api/events?limit=1000")).json()["events"]
    finally:
        stop_feed.set()
        await feeder
        medbot.terminate()
        fake.terminate()
        for p in (medbot, fake):
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()

    rows = read_truth(truth)
    track = [to_map(r["x"], r["y"], r["yaw"]) for r in rows]
    t_end = rows[-1]["t"] - (time.monotonic() - ended) if rows else 0.0
    after = [to_map(r["x"], r["y"]) for r in rows if r["t"] > t_end + 1.0]
    last = track[-1] if track else None
    numbers.update({
        "outcome": result["state"], "reason": result["reason"], "seconds": result["seconds"], "legs_done": result["legs_done"], "looks": result["looks"],
        "states": states, "pressed": pressed, "seen_by": result["seen_by"],
        "true_m": round(sum(math.dist((a.x, a.y), (b.x, b.y)) for a, b in zip(track, track[1:])), 2),
        "true_to_exit_m": None if last is None else round(math.hypot(last.x - EXIT[0], last.y - EXIT[1]), 3),
        "moved_after_the_end_m": round(math.dist((after[0].x, after[0].y), (after[-1].x, after[-1].y)), 3) if len(after) > 1 else 0.0,
        "true_top_speed": [round(max((abs(r[k]) for r in rows), default=0.0), 3) for k in ("vx", "vy", "w")],
        "mission_log": [[e["kind"], {k: v for k, v in e["data"].items() if k in ("outcome", "reason", "source", "by", "distance_m", "leg", "along_m", "turn", "heading")}]
                        for e in log if str(e["kind"]).startswith(("walk.", "lead."))],
    })  # fmt: skip
    floor = FloorMap.load(yaml_file)
    legs = [e["data"] for e in log if e["kind"] == "walk.planned"]
    marks = [("start", (0, 120, 0), (plan["start"]["x"], plan["start"]["y"])), ("the exit (a stand-in)", (0, 140, 60), EXIT)]
    picture_out = draw.render(floor, allowed=GridPlanner().allowed(floor)[0],
                              lines=[("the lead's path", draw.PLAN, [tuple(p) for p in plan["path"]]), ("really walked (the stand-in's truth)", draw.TRUE, [(p.x, p.y) for p in track])],
                              marks=marks + [(f"leg {i + 1}", (150, 0, 150), (d["x"], d["y"])) for i, d in enumerate(legs)],
                              title=[f"{name}: {about}", f"{numbers['outcome']}: {numbers['reason']}; {numbers['legs_done']} legs, {numbers['looks']} pictures looked at",
                                     f"walked {numbers['true_m']} m, {numbers['true_to_exit_m']} m from the exit at the end"])  # fmt: skip
    numbers["drawing"] = str(draw.save(picture_out, out / f"{name}.png"))
    return numbers


async def serve(port: int, out: Path, seconds: float, odom_scale: float = 1.0, lead: bool = False) -> None:
    """The arrive case's set-up, left running for a person at the panel: http://127.0.0.1:PORT/panel. With lead: the
    lead case's too (the exit beside the map, --allow-lead, the detector on a recorded picture with a person)."""
    yaml_file, _ = place_map(out / "place")
    extra = []
    if lead:
        yaml_file.with_name(yaml_file.stem + ".places.json").write_text(json.dumps({"schema": "medbot.places/1", "places": [
            {"id": "bench-exit", "kind": "exit", "name": "Bench exit", "x": EXIT[0], "y": EXIT[1], "note": "the bench's stand-in exit", "source": "bench"}]}))  # fmt: skip
        extra = ["--allow-lead", "--lead-leg-m", "1.0", "--lead-camera", str(PICTURES["lead"])]
    case_dir = out / "serve"
    case_dir.mkdir(parents=True, exist_ok=True)
    truth, odom_file = case_dir / "truth.csv", case_dir / "odom.jsonl"
    for f in (truth, odom_file):
        f.unlink(missing_ok=True)
    cmd_port, phone_port = free_port(), free_port()
    fake = subprocess.Popen([sys.executable, str(FAKE), "--port", str(cmd_port), "--no-camera", "--quiet", "--truth-log", str(truth),
                             "--start", ",".join(str(v) for v in START), "--phone-to", f"127.0.0.1:{phone_port}",
                             "--phone-place", PLACE_FRAME, "--phone-front-free", "3" if lead else "6"], stdout=subprocess.DEVNULL)  # fmt: skip
    medbot = subprocess.Popen([sys.executable, "-m", "medbot", "--direct-insecure", "--host", "127.0.0.1", "--cmd-port", str(cmd_port), "--no-video", "--port", str(port),
                               "--map", str(yaml_file), "--data-dir", str(case_dir / "data"), "--phone-pose", f"127.0.0.1:{phone_port}",
                               "--robot-odom", str(odom_file), "--allow-walk", *extra], cwd=ROOT)  # fmt: skip
    stop_feed = asyncio.Event()
    feeder = asyncio.create_task(feed_odometry(truth, odom_file, odom_scale, stop_feed))
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as http:
            why = await ready(http, medbot, None)
        if why:
            print(f"bench_walk: not ready: {why}", flush=True)
            await http.post("/api/pose/robot/alignment/phone")
        print(f"bench_walk: open http://127.0.0.1:{port}/panel (the stand-in robot, the odometry placed from the phone)", flush=True)
        await asyncio.sleep(seconds)
    finally:
        stop_feed.set()
        await feeder
        medbot.terminate()
        fake.terminate()
        medbot.wait(10)
        fake.wait(10)


async def run(cases: list[str], out: Path, picture: Path | None = None) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    (out / ".gitignore").write_text("*\n")
    yaml_file, to_map = place_map(out / "place")
    results = await asyncio.gather(*(run_case(c, yaml_file, to_map, out, picture) for c in cases))
    (out / "numbers.json").write_text(json.dumps(results, indent=2))
    return list(results)


def main() -> None:
    p = argparse.ArgumentParser(description="Real walks through medbot's routes, against the stand-in robot, on loopback.")
    p.add_argument("--case", nargs="+", default=list(CASES), choices=list(CASES))
    p.add_argument("--out", type=Path, default=ROOT / "nav-local" / "bench-walk")
    p.add_argument("--serve", type=int, metavar="PORT", help="set up the arrive case and leave it running for the browser")
    p.add_argument("--seconds", type=float, default=1800, help="with --serve: how long")
    p.add_argument("--odom-scale", type=float, default=1.0, help="with --serve: the odometry reads this much of the true distance")
    p.add_argument("--lead", action="store_true", help="with --serve: also an exit beside the map and --allow-lead, for Lead to safety in the panel")
    p.add_argument("--picture", type=Path, help="the search case: a recorded camera picture for the detector (default: tests/fixtures/people/lying-08.jpg)")
    a = p.parse_args()
    if a.serve:
        asyncio.run(serve(a.serve, a.out, a.seconds, a.odom_scale, a.lead))
        return
    for r in asyncio.run(run(a.case, a.out, a.picture)):
        print(f"{r['case']:8s} {str(r.get('outcome')):10s} {r.get('reason')}")
        if r["case"].startswith("lead") and "true_m" in r:
            print(f"{'':8s} states {' > '.join(s for s, _ in r['states'])}; {r['legs_done']} legs, {r['looks']} pictures; walked {r['true_m']} m in {r['seconds']} s, "
                  f"{r['true_to_exit_m']} m from the exit; moved {r['moved_after_the_end_m']} m after the end; top speed {r['true_top_speed']}")  # fmt: skip
        elif r["case"].startswith("search") and "true_m" in r:
            print(f"{'':8s} {r['legs']} legs, {r['looks']} pictures, detector {r['detector_ms']} ms; find {r['find']}; reported {r['reported']}; "
                  f"walked {r['true_m']} m in {r['seconds']} s, {r['true_back_to_start_m']} m from the start; moved {r['moved_after_the_end_m']} m after the end")  # fmt: skip
        elif "true_m" in r:
            print(f"{'':8s} plan {r.get('plan_m')} m, walked {r['true_m']} m in {r.get('seconds')} s, {r['true_to_goal_m']} m from the goal; "
                  f"moved {r['moved_after_the_end_m']} m after the end; top speed {r['true_top_speed']}; largest gap {r['largest_gap_m']}; stand/sit {r['stand_sit_frames']}")  # fmt: skip
    print(f"numbers: {a.out / 'numbers.json'}")


if __name__ == "__main__":
    main()
