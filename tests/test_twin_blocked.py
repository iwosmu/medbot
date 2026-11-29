"""A "Blocked path" tag blocks the path: the twin keeps 0.6 m from each, goes another way, or stops and says so.

The random episodes with tags in them, and their checker, are in test_twin_proof.py.
"""

import math
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.twin import params
from medbot.twin.grid import Grid
from medbot.twin.sim import Twin

from test_twin_proof import Log, a_map, assert_keeps_from, assert_path_clear, house, run, write_map

KEEP = params.BLOCKED_KEEP_M
BASE = "http://127.0.0.1:8000"


def tagged(m: dict, *tags, **more) -> tuple[Twin, list, Log]:
    """A twin whose Blocked path tags are the list returned: change the list, and the twin hears it at its next tick or command."""
    places, log = list(tags), Log()
    return Twin(m, emit=log, blocked=lambda: list(places), **more), places, log


def hall() -> dict:
    """10 x 4 m of open floor in 5 cm cells, map (0, 0) one metre in from the lower left corner."""
    return a_map(np.ones((80, 200), dtype=np.uint8), 0.05, (-1.0, -2.0))


def nearest_on(points, tag) -> float:
    """How near a path comes to a tag, looked at every centimetre."""
    best = math.inf
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        n = max(1, math.ceil(math.hypot(bx - ax, by - ay) / 0.01))
        best = min(best, min(math.dist((ax + (bx - ax) * i / n, ay + (by - ay) * i / n), tag) for i in range(n + 1)))
    return best


def test_the_number_is_the_coordinators():
    assert KEEP == 0.6 and KEEP > params.ROBOT_RADIUS_M


def test_a_cell_is_closed_when_any_point_of_it_is_nearer_than_the_keep():
    """By the ruler, cell by cell: the nearest point of the cell's square to the tag."""
    for res, tag in ((0.05, (1.02, 0.97)), (0.1, (0.3, 0.3)), (0.04, (2.0, 1.0)), (0.05, (-0.2, 1.9))):  # the last one: off the map's edge
        grid = Grid(np.ones((round(2 / res), round(3 / res)), dtype=np.uint8), round(3 / res), round(2 / res), res, 0.0, 0.0)
        open_ok = grid.mask(0.0).ok[1:-1, 1:-1].copy()
        grid.close([tag], KEEP)
        closed = open_ok & ~grid.mask(0.0).ok[1:-1, 1:-1]
        for r in range(grid.height):
            for c in range(grid.width):
                x0, y0 = c * res, (grid.height - r - 1) * res
                near = math.hypot(max(x0 - tag[0], tag[0] - (x0 + res), 0.0), max(y0 - tag[1], tag[1] - (y0 + res), 0.0))
                assert bool(closed[r, c]) == (near < KEEP - 1e-9), (res, tag, c, r, near)
        assert closed.any()
        grid.close([], KEEP)  # no tags: everything the map allows again, and the very same mask
        assert grid.mask(0.0) is grid.open_mask(0.0)


def test_a_path_keeps_the_distance_from_a_tag():
    m = hall()
    twin, tags, log = tagged(m)
    twin.teleport(0.0, 0.0, 0.0)
    straight = twin.goto(8.0, 0.0)
    assert len(straight["points"]) == 2  # nothing in the way: one straight line
    tags.append((4.0, 0.1))  # on that line
    twin.teleport(0.0, 0.0, 0.0)
    around = twin.goto(8.0, 0.0)
    assert around["t"] == "path" and len(around["points"]) > 2 and around["length_m"] > straight["length_m"]
    assert nearest_on(twin.follower.points, tags[0]) >= KEEP and nearest_on([(0.0, 0.0), (8.0, 0.0)], tags[0]) < 0.11
    assert_keeps_from(m, twin.follower.points, tags)
    assert_path_clear(m, twin.follower.points)
    now = run(twin, 60.0)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((8.0, 0.0), abs=1e-9)
    # The tag gone: straight again.
    tags.clear()
    assert len(twin.goto(0.0, 0.0)["points"]) == 2
    run(twin, 1.0, now)
    assert log.unmarked == []


def test_the_walkable_cells_show_what_the_tags_close():
    m = hall()
    twin, tags, _ = tagged(m)
    run(twin, 0.1)
    rev, before = twin.walkable_rev, np.frombuffer(twin.walkable(), dtype=np.uint8).reshape(80, 200).copy()
    tags.append((4.0, 0.0))
    now = run(twin, 0.1, 0.1)
    after = np.frombuffer(twin.walkable(), dtype=np.uint8).reshape(80, 200)
    assert twin.walkable_rev == rev + 1  # the page asks for the cells again
    row, col = 80 - round((0.0 + 2.0) / 0.05) - 1, round((4.0 + 1.0) / 0.05)
    assert before[row, col] == 2 and after[row, col] == 0 and after[row, col + 13] == 2 and after[row, col + 11] == 0  # 0.6 m to each side
    assert int((before != after).sum()) == int((after == 0).sum() - (before == 0).sum()) > 400
    tags.clear()
    run(twin, 0.1, now)
    assert twin.walkable_rev == rev + 2 and (np.frombuffer(twin.walkable(), dtype=np.uint8).reshape(80, 200) == before).all()


def test_a_tag_put_on_the_path_under_way_sends_the_walk_another_way_and_the_log_says_so():
    m = hall()
    twin, tags, log = tagged(m)
    twin.teleport(0.0, 0.0, 0.0)
    first = twin.goto(8.0, 0.0, id=7)
    now = run(twin, 3.0)  # under way, about 0.9 m along
    twin.outbox.clear()
    at = (twin.pose.x, twin.pose.y)
    tags.append((5.0, 0.0))  # on the line ahead
    now = run(twin, 0.05, now)
    stopped, path = twin.outbox
    assert stopped == {"t": "stopped", "reason": "replaced"} and path["t"] == "path" and path["id"] == 7 and path["goal"] == first["goal"]
    assert path["points"][0] == [round(at[0], 3), round(at[1], 3)] and len(path["points"]) > 2 and twin.path == path
    assert twin.mode in ("turning", "walking") and twin.goal == (8.0, 0.0)
    assert_keeps_from(m, twin.follower.points, tags)
    said = [e for e in log.events if e[0] == "twin.replanned"]
    assert said == [("twin.replanned", {"id": 7, "x": 8.0, "y": 0.0, "snapped": False, "length_m": path["length_m"], "clearance": params.COMFORT_CLEARANCE_M, "because": "blocked_tag"})]
    # It arrives, round the tag, never nearer than the keep.
    nearest = math.inf
    while twin.follower is not None:
        now = run(twin, 0.05, now)
        nearest = min(nearest, math.dist((twin.pose.x, twin.pose.y), tags[0]))
    assert (twin.pose.x, twin.pose.y) == pytest.approx((8.0, 0.0), abs=1e-9) and KEEP <= nearest < KEEP + 0.2
    assert log.kinds().count("twin.replanned") == 1 and "twin.blocked" not in log.kinds() and log.unmarked == []


def test_a_tag_beside_the_path_changes_nothing():
    twin, tags, log = tagged(hall())
    twin.teleport(0.0, 0.0, 0.0)
    twin.goto(8.0, 0.0)
    now = run(twin, 3.0)
    twin.outbox.clear()
    tags.append((5.0, 1.5))  # well off the line
    run(twin, 0.5, now)
    assert twin.outbox == [] and "twin.replanned" not in log.kinds() and twin.follower is not None and len(twin.follower.points) == 2


def test_a_tag_in_the_only_door_stops_the_walk_and_the_log_says_what_blocked_it():
    m = house()
    twin, tags, log = tagged(m)
    twin.goto(4.0, 3.0)  # to the right room: the door at x 2.0 to 2.1, y 1.0 to 2.0
    now = run(twin, 2.0)
    twin.outbox.clear()
    tags.append((2.05, 1.5))  # in the door
    now = run(twin, 0.05, now)
    assert twin.outbox == [{"t": "stopped", "reason": "blocked"}] and twin.mode == "blocked" and twin.follower is None and twin.v == 0
    assert log.events[-1] == ("twin.blocked", {"x": round(twin.pose.x, 3), "y": round(twin.pose.y, 3), "by": "tag"})
    # A click past the door says why not; one on this side walks.
    no = twin.goto(4.0, 3.0)
    assert (no["t"], no["reason"]) == ("rejected", "blocked") and log.events[-1][1]["reason"] == "blocked"
    assert twin.goto(1.0, 3.0)["t"] == "path"
    # The tag resolved (the incidents then no longer give it): the door is open again.
    tags.clear()
    assert twin.goto(4.0, 3.0)["t"] == "path"
    run(twin, 120.0, now)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((4.0, 3.0), abs=1e-9)


def test_a_tag_put_on_the_robot_lets_it_walk_out_and_never_nearer():
    m = hall()
    for offset in ((0.0, 0.0), (0.3, 0.0), (-0.2, 0.4), (0.0, -0.55)):
        twin, tags, log = tagged(m)
        twin.teleport(3.0, 0.0, 0.0)
        tag = (3.0 + offset[0], 0.0 + offset[1])
        tags.append(tag)
        now = run(twin, 0.1)
        assert twin.standing_cell(twin.pose.x, twin.pose.y) is None and twin.mode == "idle"  # it stands in a closed cell, and just stands
        goal = (3.0 + 4 * offset[0] + 3.0, 2 * offset[1])  # past the tag, when the tag is ahead
        path = twin.goto(*goal)
        assert path["t"] == "path", offset
        assert_keeps_from(m, twin.follower.points, tags)
        out = twin.follower.points[1]
        assert math.dist(out, tag) >= KEEP and math.dist(out, (3.0, 0.0)) < KEEP + 0.15  # the nearest place outside, not somewhere far
        far, was = [], math.dist((twin.pose.x, twin.pose.y), tag)
        while twin.follower is not None:
            now = run(twin, 0.05, now)
            far.append(math.dist((twin.pose.x, twin.pose.y), tag))
        outside = next(i for i, d in enumerate(far) if d >= KEEP)
        assert all(b >= a - 1e-9 for a, b in zip([was] + far[:outside], far[: outside + 1])), offset  # out: never nearer
        assert min(far[outside:]) >= KEEP - 1e-9 and (twin.pose.x, twin.pose.y) == pytest.approx(goal, abs=1e-9)  # and then it keeps away
        assert "twin.blocked" not in log.kinds()


def test_a_tag_just_ahead_in_a_corridor_is_not_walked_through():
    """The robot stands within the tag's keep, the goal is past the tag, and the corridor leaves no way round."""
    cells = np.zeros((40, 200), dtype=np.uint8)
    cells[10:30, :] = 1  # a corridor 1 m wide, 10 m long
    m = a_map(cells, 0.05, (0.0, 0.0))
    twin, tags, log = tagged(m)
    twin.teleport(3.0, 1.0, 0.0)
    tags.append((3.5, 1.0))  # half a metre ahead: the robot is inside its keep
    now = run(twin, 0.1)
    answer = twin.goto(8.0, 1.0)
    assert (answer["t"], answer["reason"]) == ("rejected", "blocked")
    # Back, away from the tag, it may go: out of the keep first.
    assert twin.goto(1.0, 1.0)["t"] == "path"
    run(twin, 30.0, now)
    assert (twin.pose.x, twin.pose.y) == pytest.approx((1.0, 1.0), abs=1e-9)
    # And a walk under way towards the tag stops in front of it.
    twin, tags, log = tagged(m)
    twin.teleport(1.0, 1.0, 0.0)
    twin.goto(8.0, 1.0)
    now = run(twin, 2.0)
    tags.append((5.0, 1.0))
    run(twin, 60.0, now)
    assert twin.mode == "blocked" and log.events[-1][1].get("by") == "tag" and twin.pose.x == pytest.approx(1.6, abs=0.01)  # where it was when the tag came


def test_cerber_cannot_be_put_inside_a_tags_keep_and_a_goal_there_moves_out():
    m = hall()
    twin, tags, log = tagged(m, (4.0, 0.0))
    run(twin, 0.1)
    # Near the edge of the keep: the nearest allowed place, as for a wall.
    assert twin.teleport(4.4, 0.0, 0.0) is None
    assert math.dist((twin.pose.x, twin.pose.y), tags[0]) >= KEEP and math.dist((twin.pose.x, twin.pose.y), (4.4, 0.0)) <= params.SNAP_DISTANCE_M
    assert log.events[-1][1]["snapped"] is True
    path = twin.goto(3.7, 0.2)
    assert path["snapped"] is True and math.dist((path["goal"]["x"], path["goal"]["y"]), tags[0]) >= KEEP
    # In a keep too wide to snap out of (tags half a metre apart over 2 x 2 m): refused, and the reason is the tags.
    tags[:] = [(3.0 + 0.5 * i, -1.0 + 0.5 * j) for i in range(5) for j in range(5)]
    put, sent = twin.teleport(4.0, 0.0, 0.0), twin.goto(4.0, 0.0)
    assert (put["t"], put["reason"]) == ("rejected", "blocked") and math.dist((put["nearest"]["x"], put["nearest"]["y"]), (4.0, 0.0)) > 1.5
    assert (sent["t"], sent["reason"]) == ("rejected", "blocked")  # and the robot itself is caught in there now: it stays
    assert [e[1]["reason"] for e in log.events[-2:]] == ["blocked", "blocked"] and log.unmarked == []


def test_tags_that_cannot_be_read_leave_the_known_ones_in_force():
    m = hall()
    state = {"tags": [(4.0, 0.0)]}

    def blocked():
        if state["tags"] == "broken":
            raise RuntimeError("the incidents are down")
        return state["tags"]

    twin = Twin(m, blocked=blocked)
    now = run(twin, 0.1)
    assert twin.tags == ((4.0, 0.0),)
    for nonsense in ("broken", [(1.0,)], [(float("nan"), 2.0)], [("a", "b")], 7, [(10**400, 0)]):
        state["tags"] = nonsense
        now = run(twin, 0.1, now)
        assert twin.tags == ((4.0, 0.0),), nonsense  # a path closed a moment ago is still closed
        assert twin.goto(4.0, 0.0)["snapped"] is True
    state["tags"] = [(4.0, 0.0), (4.0, 0.0), (2.0, 1.0)]  # the same place twice is one
    run(twin, 0.1, now)
    assert twin.tags == ((2.0, 1.0), (4.0, 0.0))
    assert Twin(None, blocked=blocked).goto(1.0, 1.0)["reason"] == "no_map"  # no map: nothing to close


def test_through_the_server_a_blocked_path_tag_closes_the_door_until_it_is_resolved(tmp_path):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    made = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=write_map(tmp_path, house()), data_dir=tmp_path / "data")

    def soon(done):
        end = time.monotonic() + 5.0
        while not done():
            assert time.monotonic() < end, "it did not happen in time"
            time.sleep(0.02)

    with TestClient(made, base_url=BASE) as client:
        rev = client.get("/api/twin/state").json()["walkable_rev"]
        assert client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0}).json()["t"] == "path"
        tag = client.post("/api/incidents", json={"type": "blocked", "x": 2.05, "y": 1.5}).json()
        soon(lambda: client.get("/api/twin/state").json()["mode"] == "blocked")  # the ticker heard of the tag and found no other way
        assert client.get("/api/twin/state").json()["walkable_rev"] == rev + 1
        assert client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0}).json()["reason"] == "blocked"
        kinds = [(e["kind"], e["data"].get("by"), e["data"].get("source")) for e in client.get("/api/events").json()["events"]]
        assert ("twin.blocked", "tag", "sim") in kinds
        # Other tags do not block; a Blocked path tag that is resolved, or was a false alarm, does not either.
        client.post("/api/incidents", json={"type": "hazard", "x": 1.0, "y": 1.5})
        for status in ("resolved", "false_alarm"):
            client.patch(f"/api/incidents/{tag['id']}", json={"status": status})
            assert client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0}).json()["t"] == "path", status
            client.patch(f"/api/incidents/{tag['id']}", json={"status": "confirmed"})
            assert client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0}).json()["reason"] == "blocked"
        # Moved out of the door, and deleted: open both times.
        client.patch(f"/api/incidents/{tag['id']}", json={"x": -1.0, "y": 3.0})
        assert client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0}).json()["t"] == "path"
        client.patch(f"/api/incidents/{tag['id']}", json={"x": 2.05, "y": 1.5})
        client.delete(f"/api/incidents/{tag['id']}")
        assert client.post("/api/twin/goto", json={"x": 4.0, "y": 3.0}).json()["t"] == "path"
