"""Tests for unified exploration + link-loss walk-back inside Twin (/panel), and explore.py bug regressions."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav.explore import GrowingMap, Mission, Phase, Scan, distances
from medbot.nav.explore_sim import World, run
from medbot.nav.pose import Pose2D
from medbot.space import load_space
from medbot.twin.sim import Twin

from test_twin_proof import house, write_map

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"
HOST = {"Host": "127.0.0.1:8000"}


def make_app(tmp_path: Path, map_file: Path | None = None):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False)
    mf = map_file or write_map(tmp_path, house())
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=mf, data_dir=tmp_path / "missions")


# --- 1. nav/explore.py bug regressions ---------------------------------------------------


def test_cannot_reach_with_stand_far_from_frontier_does_not_loop():
    """Regression: cannot_reach(goal) appends the stand point (up to 1 m from frontier); _choose must skip it."""
    walls = np.zeros((40, 60), dtype=bool)
    walls[0, :] = walls[-1, :] = walls[:, 0] = walls[:, -1] = True
    world = World(walls, 0.1)
    grid = world.empty_grid()
    mission = Mission(grid, (1.5, 2.0), sensor_range=2.0, detect_range=2.0)
    pose = Pose2D(1.5, 2.0, 0.0)
    mission.sense(pose, world.scan(pose, max_range=2.0), 0.0)

    seen_goals: list[tuple[float, float]] = []
    for _ in range(40):
        goal = mission.step(pose, 0.0)
        if goal is None or mission.phase != Phase.EXPLORE:
            break
        # Never return the exact same rejected stand point twice in a row.
        assert all(math.dist(goal, prev) >= 0.49 for prev in seen_goals), f"repeated unreachable goal {goal}"
        seen_goals.append(goal)
        mission.cannot_reach(goal)
    assert mission.phase in (Phase.RETURN, Phase.DONE)


def test_distances_does_not_cut_corners():
    allowed = np.array(
        [
            [True, False],
            [False, True],
        ],
        dtype=bool,
    )
    d = distances(allowed, (0, 0), 0.1)
    assert math.isinf(d[1, 1])


def test_return_home_snaps_when_start_near_wall():
    """Regression: if home is slightly inside the wall inflation margin, return phase snaps to nearest allowed cell."""
    walls = np.zeros((40, 40), dtype=bool)
    walls[0, :] = walls[-1, :] = walls[:, 0] = walls[:, -1] = True
    world = World(walls, 0.1)
    grid = world.empty_grid()
    home = (0.35, 2.0)  # 0.25 m from left wall (< 0.46 m inflate_m)
    mission = Mission(grid, home, sensor_range=4.0, detect_range=3.0)
    start = Pose2D(1.0, 2.0, 0.0)
    mission.sense(start, world.scan(start, max_range=4.0), 0.0)
    mission.person_seen(1.5, 2.0, 1.0, 0.5)
    target = mission.step(Pose2D(2.0, 2.0, 0.0), 1.0)
    assert target is not None and mission.phase == Phase.RETURN
    plan = mission.planner.plan(grid.floor_map(), (2.0, 2.0), target)
    assert plan.ok, plan


def test_world_from_space_loads_space_v1():
    space_dir = ROOT / "spaces" / "space-v1"
    if not space_dir.exists():
        pytest.skip("spaces/space-v1 not present")
    sp = load_space(space_dir)
    world = World.from_space(sp)
    assert world.walls.ndim == 2 and world.walls.any() and (~world.walls).any()
    assert len(world.people) == len(sp.people) == 3
    grid = world.empty_grid(resolution=0.1)
    mission = Mission(grid, (sp.start.x, sp.start.y), budget_s=15.0)
    result = run(world, mission, Pose2D(sp.start.x, sp.start.y, math.radians(sp.start.yaw_deg)))
    assert result.time_s >= 0.0 and mission.grid.seen_m2 > 5.0


# --- 2. Unified Twin Exploration (/api/twin/explore/*) -----------------------------------


def test_twin_explore_grows_map_finds_person_and_creates_incident(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        hub = app.state.twin_hub
        # Inject one hidden person in the second room of house() (> 3 m away, behind a wall) so exploration walks to find them.
        hub.twin.explore.people = [(3.8, 2.5, "test patient")]
        hub.twin.explore.world.people = [(3.8, 2.5)]
        hub.twin.set_scale(8)

        snap = client.post("/api/twin/explore/start", json={"strategy": "gain", "budget_s": 180, "return_when_found": True}).json()
        assert snap["active"] is True and snap["phase"] == "explore" and snap["grid"] is not None

        # Step simulated time forward directly via Twin.advance (fast, deterministic).
        t = hub.twin._clock
        for _ in range(300):
            t += 0.25
            hub.twin.advance(t)
            if not hub.twin.explore.active:
                break

        after = client.get("/api/twin/explore").json()
        assert after["seen_m2"] > 4.0 and after["searched_m2"] > 2.0
        assert len(after["found"]) == 1 and after["found"][0]["name"] == "test patient"

        # Gzipped byte grid is valid and contains cells 0..4.
        r = client.get("/api/twin/explore/grid")
        assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
        cells = np.frombuffer(r.content, dtype=np.uint8)
        assert cells.size == after["grid"]["width"] * after["grid"]["height"]
        assert set(np.unique(cells)) <= {0, 1, 2, 3, 4}

        # Report JSON works.
        rep = client.get("/api/twin/explore/report").json()
        assert rep["found"] is True and rep["source"] == "sim"

        # Auto-pinned Injured person incident exists on the map.
        incidents = client.get("/api/incidents").json()["incidents"]
        casualties = [i for i in incidents if i["type"] == "casualty"]
        assert len(casualties) == 1 and "test patient" in casualties[0]["name"]

        # Reset clears grid.
        reset = client.post("/api/twin/explore/reset").json()
        assert reset["active"] is False and reset["phase"] == "idle" and reset["grid"] is None


# --- 3. Unified Twin Simulated Link-Loss & Walk-Back in Legs -----------------------------


def test_twin_recovery_walk_back_in_legs_and_wait(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        hub = app.state.twin_hub
        twin: Twin = hub.twin

        # Arm walk-back in legs and walk ~2.2 m forward.
        cfg = client.post("/api/twin/recovery/config", json={"walk_back": True}).json()
        assert cfg["enabled"] is True and cfg["state"] == "drive"

        assert client.post("/api/twin/goto", json={"x": 1.2, "y": 2.5}).json()["t"] == "path"
        t = twin._clock
        for _ in range(180):
            t += 0.05
            twin.advance(t)
        assert twin.odometer > 1.5
        assert client.get("/api/twin/recovery").json()["record_s"] > 3.0

        # Cut the simulated link -> enters pause, then leg 1, then listen after leg 1.
        cut = client.post("/api/twin/recovery/config", json={"cut": True}).json()
        assert cut["cut"] is True and cut["state"] == "pause"

        # Manual goto is refused while recovery holds motion.
        assert client.post("/api/twin/goto", json={"x": 0.5, "y": 0.5}).json()["reason"] == "recovery"

        seen_states: list[tuple[str, int]] = []
        for _ in range(600):
            t += 0.05
            twin.advance(t)
            st = (twin.recovery.state, twin.recovery.leg)
            if not seen_states or seen_states[-1] != st:
                seen_states.append(st)
            if twin.recovery.state == "wait":
                break

        assert ("back", 1) in seen_states
        assert ("listen", 1) in seen_states
        assert twin.recovery.state == "wait"

        # Restore link, probe 2 s, then resume.
        client.post("/api/twin/recovery/config", json={"cut": False})
        resumed = client.post("/api/twin/recovery/resume").json()
        assert resumed["state"] == "drive"


def test_twin_recovery_hiccup_in_pause_resumes_drive(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        hub = app.state.twin_hub
        twin: Twin = hub.twin
        client.post("/api/twin/recovery/config", json={"walk_back": True})
        client.post("/api/twin/goto", json={"x": 1.2, "y": 2.5})
        t = twin._clock
        for _ in range(60):
            t += 0.05
            twin.advance(t)
        client.post("/api/twin/recovery/config", json={"cut": True})
        t += 0.5
        twin.advance(t)
        assert twin.recovery.state == "pause"
        restored = client.post("/api/twin/recovery/config", json={"cut": False}).json()
        assert restored["state"] == "drive"
