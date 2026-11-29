"""Tests for the unified simulated mission (room + building search), real-watchdog recovery in Twin, and explore.py regressions."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app, load_map
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav.explore import Mission, Phase, distances
from medbot.nav.explore_sim import World, run
from medbot.nav.pose import Pose2D
from medbot.space import load_space
from medbot.twin.sim import Twin

from test_twin_proof import house, write_map

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"
HOST = {"Host": "127.0.0.1:8000"}


def make_app(tmp_path: Path, map_file: Path | None = None):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False, insecure=True)
    mf = map_file or write_map(tmp_path, house())
    return create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=mf, data_dir=tmp_path / "missions")


def advance_steps(twin: Twin, steps: int, dt: float = 0.05) -> None:
    t = twin._clock
    for _ in range(steps):
        t += dt
        twin.advance(t)


def walk_and_cut(client: TestClient, twin: Twin, goal: tuple[float, float] = (1.2, 2.5), steps: int = 180) -> None:
    """Enable real-watchdog walk-back, walk toward goal so a record builds up, then cut the link."""
    cfg = client.post("/api/twin/recovery/config", json={"walk_back": True}).json()
    assert cfg["enabled"] is True and cfg["state"] == "drive" and cfg["linked"] is True
    assert client.post("/api/twin/goto", json={"x": goal[0], "y": goal[1]}).json()["t"] == "path"
    advance_steps(twin, steps)
    assert twin.odometer > 0.5
    assert client.get("/api/twin/recovery").json()["record_s"] > 1.0
    cut = client.post("/api/twin/recovery/config", json={"cut": True}).json()
    assert cut["cut"] is True and cut["linked"] is False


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


# --- 2. Unified Simulated Mission: Explore the building (/api/twin/search) ---------------


@pytest.mark.parametrize("strategy", ["gain", "nearest"])
def test_full_building_search_checks_both_rooms_through_door_and_excludes_sealed_closet(strategy):
    twin = Twin(house(), start=(0, 0, 0))
    started = twin.search_start("building", strategy)
    assert started["explore"]["budget_s"] is None
    assert started["explore"]["coverage"]["remaining_m2"] > 0
    assert started["explore"]["coverage"]["disconnected_m2"] > 0
    floor = twin.search.frontiers.floor
    assert floor.reachable[floor.grid.cell(3.2, 2.5)]
    assert not floor.reachable[floor.grid.cell(5, -0.5)]  # free floor inside the sealed closet
    crossed_door = False
    for _ in range(6000):
        twin._step()
        if 1.98 <= twin.pose.x <= 2.12:
            assert 1.39 <= twin.pose.y <= 1.61
            crossed_door = True
        if not twin.search.active:
            break
    report = twin.search.report()
    coverage = report["explore"]["coverage"]
    assert crossed_door and report["phase"] == "done"
    assert coverage["complete"] and coverage["fraction"] == 1
    assert coverage["remaining_m2"] == 0 and coverage["searched_m2"] == coverage["reachable_m2"]
    assert report["why_back"] == "all reachable floor was checked by the camera"


def test_time_limited_search_recovers_if_its_frontier_targets_cannot_be_walked_to(monkeypatch):
    # Frontiers from the growing LiDAR map can disagree with the simulation's full robot-clearance map.
    monkeypatch.setattr(Mission, "_choose", lambda self, pose: (-50, -50))
    twin = Twin(house(), start=(0, 0, 0))
    report = twin.search_start("building", budget_s=300)
    assert report["phase"] == "walking" and twin.path is not None
    assert twin.search.frontiers.mission.coverage_pass
    assert twin.standing_cell(*report["goal"]) is not None


def test_blocked_door_keeps_original_floor_total_and_reports_the_unchecked_room():
    tags = []
    twin = Twin(house(), start=(0, 0, 0), blocked=lambda: tags)
    initial = twin.search_start("building")["explore"]["coverage"]
    tags.append((2.05, 1.5))  # the only way to the second room, after the mission has started
    for _ in range(3000):
        twin.advance(twin._clock + 0.05)
        assert twin.pose.x < 2.0
        if not twin.search.active:
            break
    report = twin.search.report()
    coverage = report["explore"]["coverage"]
    assert report["phase"] == "done" and "no route" in report["why_back"]
    assert coverage["reachable_m2"] == initial["reachable_m2"]
    assert not coverage["complete"] and coverage["remaining_m2"] > 0


def test_short_time_budget_preserves_unchecked_floor_in_report():
    twin = Twin(house(), start=(0, 0, 0))
    twin.search_start("building", budget_s=10)
    for _ in range(1500):
        twin._step()
        if not twin.search.active:
            break
    report = twin.search.report()
    assert "time limit" in report["why_back"] and report["phase"] == "done"
    coverage = report["explore"]["coverage"]
    assert not coverage["complete"] and coverage["remaining_m2"] > 0
    assert coverage["searched_m2"] + coverage["remaining_m2"] == pytest.approx(coverage["reachable_m2"])


def test_explore_the_building_grows_grid_finds_person_and_reports_sim_incident(tmp_path):
    """POST /api/twin/search {area: 'building'} grows the frontier grid, finds a hidden person, and reports an Injured person with source='sim'."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        twin.hidden_people = [(3.8, 2.5, "test patient")]
        twin.set_scale(8)

        # Before any search, GET /api/twin/search and /api/twin/search/grid return 404.
        assert client.get("/api/twin/search").status_code == 404
        assert client.get("/api/twin/search/grid").status_code == 404

        started = client.post("/api/twin/search", json={"area": "building", "strategy": "gain", "budget_s": 300}).json()
        assert started["t"] == "search" and started["area"] == "building" and started["phase"] == "walking"
        assert started["explore"] is not None and started["explore"]["grid"] is not None

        for _ in range(500):
            advance_steps(twin, 1, dt=0.1)
            if not twin.search.active:
                break

        report = client.get("/api/twin/search").json()
        assert report["area"] == "building" and report["phase"] == "done" and report["source"] == "sim"
        assert report["find"] is not None and report["reported"] is not None
        assert report["explore"]["seen_m2"] > 4.0 and report["explore"]["searched_m2"] > 2.0
        assert report["explore_report"]["seen_m2"] > 4.0
        assert report["explore_report"]["phase"] == "done" and report["explore_report"]["reason"] == "a person found"
        assert report["explore_report"]["coverage"] == report["explore"]["coverage"]

        r = client.get("/api/twin/search/grid")
        assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
        grid_meta = report["explore"]["grid"]
        cells = np.frombuffer(r.content, dtype=np.uint8)
        assert cells.size == grid_meta["width"] * grid_meta["height"]
        assert set(np.unique(cells)) <= {0, 1, 2, 3, 4}

        # Reported find becomes an Injured person incident clearly tagged source="sim".
        incidents = client.get("/api/incidents").json()["incidents"]
        casualties = [i for i in incidents if i["type"] == "casualty"]
        assert len(casualties) == 1 and casualties[0]["source"] == "sim" and casualties[0]["radius"] > 0

        # Invalid area / strategy / budget get 422.
        assert client.post("/api/twin/search", json={"area": "mars"}).status_code == 422
        assert client.post("/api/twin/search", json={"area": "building", "strategy": "random"}).status_code == 422
        assert client.post("/api/twin/search", json={"area": "building", "budget_s": 5}).status_code == 422


# --- 3. Real-Watchdog Walk-Back in Twin (src/medbot/twin/recovery.py) --------------------


def test_twin_recovery_walk_back_in_legs_and_wait(tmp_path):
    """Real onboard/medbot_watchdog.py in Twin: 0.5 s timeout -> 2 s pause -> 1 m legs + 5 s listens -> wait."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        walk_and_cut(client, twin)

        # Before the watchdog's 500 ms silence timeout expires, state is still "drive" and goto is refused with "link".
        snap0 = client.get("/api/twin/recovery").json()
        assert snap0["state"] == "drive" and snap0["watchdog"]["back_mps"] == 0.15 and snap0["watchdog"]["leg_m"] == 1.0
        assert client.post("/api/twin/goto", json={"x": 0.5, "y": 0.5}).json()["reason"] == "link"

        # After 0.6 s of silence, the real watchdog stops the robot and enters pause (BACK, leg 0).
        advance_steps(twin, 12)
        assert twin.recovery.state == "pause"
        assert client.post("/api/twin/goto", json={"x": 0.5, "y": 0.5}).json()["reason"] == "recovery"

        # Panel Stop while the link is cut must NOT restore the link or end the walk back.
        client.post("/api/twin/stop")
        rec_after_stop = client.get("/api/twin/recovery").json()
        assert rec_after_stop["cut"] is True and rec_after_stop["state"] == "pause"
        assert "did not reach" in rec_after_stop["reason"]

        seen_states: list[tuple[str, int]] = []
        t = twin._clock
        for _ in range(900):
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

        # Answering while the link is still cut is refused (409).
        assert client.post("/api/twin/recovery/resume").status_code == 409
        assert client.post("/api/twin/recovery/probe", json={"vx": 0.3, "vy": 0.0, "seconds": 2}).status_code == 409

        # Restore link, let pings flow, then resume.
        client.post("/api/twin/recovery/config", json={"cut": False})
        advance_steps(twin, 4)
        resumed = client.post("/api/twin/recovery/resume").json()
        assert resumed["state"] == "drive" and resumed["linked"] is True


def test_twin_recovery_hiccup_in_pause_resumes_drive(tmp_path):
    """A link restored during the 2 s pause sends 3 pings within 1 s and resumes DRIVE without walking back."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        walk_and_cut(client, twin, steps=80)
        advance_steps(twin, 14)  # 0.7 s > 0.5 s timeout, inside 2 s pause
        assert twin.recovery.state == "pause"

        client.post("/api/twin/recovery/config", json={"cut": False})
        advance_steps(twin, 5)  # >= 3 pings reach the watchdog within 1 s
        assert client.get("/api/twin/recovery").json()["state"] == "drive"


def test_twin_recovery_link_returns_mid_leg_stops_and_waits(tmp_path):
    """When the link returns during leg 1 of a walk back, the real watchdog stops immediately and waits."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        walk_and_cut(client, twin)
        advance_steps(twin, 75)  # past 0.5 s timeout + 2.0 s pause + into leg 1
        assert (twin.recovery.state, twin.recovery.leg) == ("back", 1)

        client.post("/api/twin/recovery/config", json={"cut": False})
        advance_steps(twin, 5)
        rec = client.get("/api/twin/recovery").json()
        assert rec["state"] == "wait" and rec["linked"] is True


def test_twin_recovery_probe_and_operator_stop_with_link_up(tmp_path):
    """From WAIT with link up, probe walks forward and operator Stop ends it cleanly over the live link."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        walk_and_cut(client, twin, steps=80)
        advance_steps(twin, 70)
        client.post("/api/twin/recovery/config", json={"cut": False})
        advance_steps(twin, 5)
        assert twin.recovery.state == "wait"

        assert client.post("/api/twin/recovery/probe", json={"vx": 0.0, "vy": 0.0, "seconds": 2}).status_code == 422
        assert client.post("/api/twin/recovery/probe", json={"vx": 0.3, "vy": 0.0, "seconds": 99}).status_code == 422

        before_odo = twin.odometer
        probed = client.post("/api/twin/recovery/probe", json={"vx": 0.3, "vy": 0.0, "seconds": 3.0}).json()
        assert probed["state"] == "probe"
        advance_steps(twin, 15)
        assert twin.odometer > before_odo + 0.1

        client.post("/api/twin/stop")
        assert client.get("/api/twin/recovery").json()["state"] == "drive"


def test_twin_recovery_bumped_against_wall_never_enters_obstacle(tmp_path):
    """During a probe/walk-back into a wall, the body stops at the wall (bumped=True) and stays in allowed floor."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        client.post("/api/twin/teleport", json={"x": 0.1, "y": 1.0, "yaw": 0.0})
        walk_and_cut(client, twin, goal=(1.0, 1.0), steps=60)
        advance_steps(twin, 70)
        client.post("/api/twin/recovery/config", json={"cut": False})
        advance_steps(twin, 5)
        assert twin.recovery.state == "wait"

        assert client.post("/api/twin/recovery/probe", json={"vx": 0.3, "vy": 0.0, "seconds": 8.0}).status_code == 200
        saw_bump = False
        for _ in range(170):
            advance_steps(twin, 1)
            assert twin.may_stand(twin.pose.x, twin.pose.y)
            if twin.recovery.bumped:
                saw_bump = True
                break
        assert saw_bump


def test_two_twins_do_not_steal_each_others_watchdog_logs(tmp_path):
    """Regression: Recovery captures watchdog log lines per-instance, not in a shared module-global list."""
    m = load_map(write_map(tmp_path, house()))
    tw1 = Twin(m, now=100.0)
    tw2 = Twin(m, now=100.0)
    tw1.recovery.configure(walk_back=True)
    tw2.recovery.configure(walk_back=True)
    tw1.goto(1.2, 2.5)
    for i in range(40):
        tw1.advance(100.0 + (i + 1) * 0.05)
    tw1.recovery.configure(cut=True)
    for i in range(15):
        tw1.advance(102.0 + (i + 1) * 0.05)
    tw2.recovery._said()
    assert "no velocity" in tw1.recovery.reason
    assert "no velocity" not in tw2.recovery.reason


# --- 4. Unified Search (room + building) + Recovery interactions -------------------------


def test_search_pauses_on_link_cut_resumes_after_hiccup_and_returns_after_walk_back(tmp_path):
    """With walk-back on: a short hiccup resumes the search; an actual walk-back resumes into returning."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        client.post("/api/twin/recovery/config", json={"walk_back": True})
        started = client.post("/api/twin/search", json={"area": "building", "budget_s": 300}).json()
        assert started["t"] == "search" and started["phase"] == "walking"
        advance_steps(twin, 80)

        # 1) Short hiccup (heals inside 2 s pause, before any walk-back leg): search pauses and then continues exploring!
        client.post("/api/twin/recovery/config", json={"cut": True})
        assert twin.search.phase == "paused"
        advance_steps(twin, 14)  # 0.7 s: watchdog enters "pause", leg == 0
        assert twin.recovery.state == "pause"
        client.post("/api/twin/recovery/config", json={"cut": False})
        advance_steps(twin, 6)  # 3+ pings restore DRIVE without walking back
        assert twin.recovery.state == "drive"
        assert twin.search.phase in ("walking", "looking") and twin.search.walked_back is False

        # 2) Long loss (watchdog walks back leg 1): after operator answers, search goes to returning!
        advance_steps(twin, 60)
        client.post("/api/twin/recovery/config", json={"cut": True})
        assert twin.search.phase == "paused"
        # Starting a new search while link is down or watchdog holds motion is refused.
        assert client.post("/api/twin/search", json={"area": "room"}).json()["reason"] == "link"
        advance_steps(twin, 75)  # into leg 1
        assert (twin.recovery.state, twin.recovery.leg) == ("back", 1)
        assert client.post("/api/twin/search", json={"area": "room"}).json()["reason"] == "recovery"
        client.post("/api/twin/recovery/config", json={"cut": False})
        advance_steps(twin, 5)
        assert twin.recovery.state == "wait"
        client.post("/api/twin/recovery/resume")
        advance_steps(twin, 2)
        assert twin.search.walked_back is True and twin.search.phase == "returning"


def test_rejected_goto_leaves_active_search_running_while_valid_goto_ends_it(tmp_path):
    """Regression: clicking an occupied cell (rejected goto) must NOT kill an active search or exploration."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        assert client.post("/api/twin/search", json={"area": "building", "budget_s": 300}).json()["phase"] == "walking"
        # Click inside the cabinet -> rejected ("occupied"), search MUST stay active!
        rej = client.post("/api/twin/goto", json={"x": -1.4, "y": -0.4}).json()
        assert rej["t"] == "rejected" and rej["reason"] == "occupied"
        assert twin.search.active and twin.search.phase == "walking"

        # Valid floor click takes over and ends the search.
        ok = client.post("/api/twin/goto", json={"x": 1.0, "y": 1.0}).json()
        assert ok["t"] == "path"
        assert not twin.search.active and twin.search.phase == "stopped" and twin.search.reason == "operator"


def test_starting_room_search_replaces_building_exploration_and_vice_versa(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        assert client.post("/api/twin/search", json={"area": "building", "budget_s": 300}).json()["area"] == "building"
        first = twin.search
        assert first.active
        assert client.post("/api/twin/search", json={"area": "room"}).json()["area"] == "room"
        assert not first.active and first.reason == "replaced"
        assert twin.search.active and twin.search.area == "room"
        # Room search has no exploration grid -> 404.
        assert client.get("/api/twin/search/grid").status_code == 404


def test_ws_search_refused_when_control_is_false(tmp_path):
    """Regression: Hub.hear(control=False) must refuse WS 'search' just like 'goto'/'teleport'/'scale'."""
    app = make_app(tmp_path)
    with TestClient(app, base_url=BASE) as client:
        hub = app.state.twin_hub
        from medbot.twin.api import Tab

        tab = Tab(None)
        hub.hear(tab, '{"t": "search", "area": "building"}', control=False)
        msg = tab.waiting.get_nowait()
        assert '"reason": "verify_robot"' in msg and '"what": "search"' in msg
        assert hub.twin.search is None
