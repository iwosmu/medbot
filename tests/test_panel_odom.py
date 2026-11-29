"""The real robot in the panel (static/panel/odom.js): what the menu says and how the model is drawn,
from /api/pose's "robot" block (medbot --robot-odom, nav/odom.py). Run in node, as the page runs it.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ODOM_JS = ROOT / "src" / "medbot" / "static" / "panel" / "odom.js"
NODE = shutil.which("node")

PLACED = {"state": "fresh", "age": 0.05, "stale_after": 1.0, "heard_at": 1000.0, "standing": True, "phone": False,
          "pose": {"x": 1.234, "y": -2.5, "heading": 1.5708}, "walked_m": 3.21, "placed_by": "operator",
          "dropped_why": None, "ended": None}  # fmt: skip


def run(calls: list) -> list:
    """Each call is [function, robot, now]; returns what each one returned."""
    script = f"import * as o from {json.dumps(ODOM_JS.as_uri())};\n" f"const calls = {json.dumps(calls)};\n" "console.log(JSON.stringify(calls.map(([f, r, now]) => o[f](r, now))));"
    r = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=20, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def test_placed_and_fresh_is_live_and_says_where_and_how_far():
    now, words = run([["odomNow", PLACED, 1100.0], ["odomWords", PLACED, 1100.0]])
    assert now == {"state": "fresh", "age": pytest.approx(0.15), "look": "live"}
    assert words == {"mode": "Standing", "where": "at 1.2, −2.5 m · heading 90° · walked 3.2 m", "why": "Placed on the map by the operator.", "kind": "live", "place": True}


def test_the_page_not_hearing_from_medbot_makes_fresh_odometry_stale():
    """The block said fresh, but it came 2 s ago: the panel shows it stale, with its age."""
    now, words = run([["odomNow", PLACED, 3000.0], ["odomWords", PLACED, 3000.0]])
    assert now["state"] == "stale" and now["look"] == "stale" and now["age"] == pytest.approx(2.05)
    assert words["mode"] == "No odometry" and words["kind"] == "stale" and not words["place"]
    assert words["why"] == "No odometry for 2 s. The model shows its last place."


def test_stale_from_the_server_and_the_source_ended():
    robot = PLACED | {"state": "stale", "age": 4.0, "pose": None, "placed_by": None, "ended": "the source ended (exit 0)"}
    now, words = run([["odomNow", robot, 1000.0], ["odomWords", robot, 1000.0]])
    assert now["look"] == "none"  # not on the map: no model
    assert words["why"] == "No odometry for 4 s. The source ended (exit 0)." and words["where"] == "walked 3.2 m"


def test_no_odometry_yet():
    robot = {"state": "none", "age": None, "stale_after": 1.0, "heard_at": 1000.0, "standing": None, "pose": None, "walked_m": 0.0}
    now, words = run([["odomNow", robot, 1500.0], ["odomWords", robot, 1500.0]])
    assert now == {"state": "none", "age": None, "look": "none"}
    assert words == {"mode": "No odometry", "where": "", "why": "No odometry from the robot yet.", "kind": "wait", "place": False}


def test_lying_down_is_said_and_cannot_be_placed():
    robot = PLACED | {"standing": False, "pose": None, "placed_by": None}
    (words,) = run([["odomWords", robot, 1000.0]])
    assert words["mode"] == "Lying down" and not words["place"] and "stands up" in words["why"]


def test_standing_and_not_placed_asks_to_place_it_and_says_why_a_placement_was_dropped():
    robot = PLACED | {"pose": None, "placed_by": None, "dropped_why": "the robot stood up again: its odometry starts again from here"}
    now, words = run([["odomNow", robot, 1000.0], ["odomWords", robot, 1000.0]])
    assert now["look"] == "none"  # the simulated robot is not shown in its place
    assert words["mode"] == "Not placed" and words["kind"] == "ask" and words["place"]
    assert words["why"].startswith("The robot stood up again: its odometry starts again from here. Standing, but not on the map yet.")


def test_without_the_option_there_is_nothing():
    assert run([["odomNow", None, 0], ["odomWords", None, 0]]) == [None, None]


def test_the_panel_reaches_the_robot_only_through_medbots_placing_routes():
    """The panel tells medbot where the robot stands, nothing more. test_panel_skeleton.py checks that no panel file
    opens the drive socket or the posture and stop routes."""
    api = (ROOT / "src" / "medbot" / "static" / "panel" / "api.js").read_text()
    assert '"/api/pose/robot/alignment"' in api and '"/api/pose/robot/alignment/phone"' in api


WALK = {"allowed": True, "why_off": None, "state": "idle", "plan": None, "progress": None, "check": None, "result": None,
        "rules": {"max_plan_m": 5.0, "vx": 0.3}}  # fmt: skip


def test_walk_words_from_off_to_arrived():
    planned = WALK | {"state": "planned", "plan": {"id": 1, "goal": {"x": 3.0, "y": 2.0}, "length_m": 2.24}}
    walking = WALK | {"state": "walking", "plan": planned["plan"], "progress": {"along_m": 1.12, "length_m": 2.24, "seconds": 4.2},
                      "check": {"gap_m": 0.03}}  # fmt: skip
    arrived = WALK | {"state": "ended", "result": {"outcome": "arrived", "reason": "0.12 m from the goal, as believed", "walked_m": 2.1, "to_goal_m": 0.12}}
    stopped = WALK | {"state": "ended", "result": {"outcome": "cancelled", "reason": "Stop in the panel", "walked_m": 0.45, "to_goal_m": 0.64}}
    off = WALK | {"allowed": False, "why_off": "real walks are off: start medbot with --allow-walk"}
    w = run([["walkWords", None, None], ["walkWords", off, None], ["walkWords", WALK, None], ["walkWords", planned, None], ["walkWords", walking, None],
             ["walkWords", arrived, None], ["walkWords", stopped, None]])  # fmt: skip
    assert w[0] is None
    assert (w[1]["title"], w[1]["line"], w[1]["kind"], w[1]["go"]) == ("Real walks are off", "Start medbot with --allow-walk.", "off", False)
    assert w[2]["line"] == "Click the floor where the robot should go: up to 5.0 m, 0.3 m/s. Nothing moves before Walk here." and not w[2]["go"]
    assert (w[3]["title"], w[3]["line"], w[3]["kind"], w[3]["go"]) == ("Plan: 2.2 m", "To 3.0, 2.0. Nothing moves before Walk here.", "plan", True)
    assert w[4]["title"] == "Walking: 1.1 of 2.2 m" and w[4]["progress"] == pytest.approx(0.5) and "0.03 m apart" in w[4]["line"] and not w[4]["go"]
    assert (w[5]["title"], w[5]["line"], w[5]["kind"]) == ("Arrived", "0.12 m from the goal, as believed. Walked 2.10 m.", "done")
    assert (w[6]["title"], w[6]["line"], w[6]["kind"]) == ("Stopped", "Stop in the panel. 0.64 m from the goal, as the phone says. Walked 0.45 m.", "warn")


def test_the_walk_says_what_the_phone_and_the_odometry_each_walked_and_the_gap_against_its_limit():
    """From the walk's start (nav/walk.py CrossCheck): the operator sees the scale while it walks and when it ends."""
    check = {"phone_m": 1.22, "odom_m": 0.85, "gap_m": 0.37, "limit_m": 0.93}
    walking = WALK | {"state": "walking", "plan": {"id": 1, "goal": {"x": 3.0, "y": 2.0}, "length_m": 2.24},
                      "progress": {"along_m": 1.12, "length_m": 2.24, "seconds": 4.2}, "check": check}  # fmt: skip
    ended = WALK | {"state": "ended", "result": {"outcome": "arrived", "reason": "0.12 m from the goal, as believed", "walked_m": 2.1, "to_goal_m": 0.12, "check": check}}
    a, b = run([["walkWords", walking, None], ["walkWords", ended, None]])
    assert a["line"] == "4 s · phone 1.22 m, odometry 0.85 m, 0.37 m apart (limit 0.93 m)"
    assert b["line"] == "0.12 m from the goal, as believed. Walked 2.10 m. Phone 1.22 m, odometry 0.85 m, 0.37 m apart (limit 0.93 m)."


def test_a_refused_click_is_said_and_offers_no_walk():
    (w,) = run([["walkWords", WALK, "goal blocked: the goal is not seen by the scan"]])
    assert (w["line"], w["kind"], w["go"]) == ("Not possible: goal blocked: the goal is not seen by the scan.", "warn", False)


def test_a_turn_on_the_spot_says_turning_and_turned_not_walking_0_m():
    turning = WALK | {"state": "walking", "plan": {"id": 3, "turn": 3.1, "length_m": 0.0}, "progress": {"along_m": 0.0, "length_m": 0.0, "seconds": 2.0}}
    turned = WALK | {"state": "ended", "result": {"outcome": "arrived", "reason": "it faces 178 deg, 3 deg from the heading asked", "turn": True}}
    a, b = run([["walkWords", turning, None], ["walkWords", turned, None]])
    assert a["title"] == "Turning on the spot" and a["kind"] == "live" and a["progress"] is None
    assert b["title"] == "Turned on the spot" and b["kind"] == "done"


def test_a_hold_says_why_the_robot_stands_and_for_how_long():
    """2026-11-29: a short gap in the link holds the walk (nav/follower.py); the panel says it and the limit."""
    progress = {"along_m": 1.12, "length_m": 2.24, "seconds": 4.2, "holding": {"why": "no fresh position", "seconds": 1.2, "limit_s": 2.5}}
    walking = WALK | {"state": "walking", "plan": {"id": 1, "goal": {"x": 3.0, "y": 2.0}, "length_m": 2.24}, "progress": progress}
    view = walking | {"progress": progress | {"holding": {"why": "no fresh view ahead", "seconds": 0.4, "limit_s": 2.5}}}
    a, b = run([["walkWords", walking, None], ["walkWords", view, None]])
    assert (a["title"], a["kind"]) == ("Holding: no fresh position", "warn") and a["progress"] == pytest.approx(0.5)
    assert a["line"] == "The robot stands 1.2 of 2.5 s. It goes on by itself when the link is back; after that it stops."
    assert b["title"] == "Holding: no fresh view ahead"


def test_with_no_ultrasound_the_walk_says_the_robot_does_not_see_glass():
    glass = "No ultrasound: the robot does not see glass."
    planned = WALK | {"state": "planned", "plan": {"id": 1, "goal": {"x": 3.0, "y": 2.0}, "length_m": 2.24}, "glass": glass}
    walking = planned | {"state": "walking", "progress": {"along_m": 1.12, "length_m": 2.24, "seconds": 4.2}}
    a, b = run([["walkWords", planned, None], ["walkWords", walking, None]])
    assert a["line"].endswith(glass) and b["line"].endswith(glass)


def test_walk_pose_odom_says_where_the_position_comes_from_and_the_phones_warning():
    """--walk-pose odom (nav/walk.py): the odometry's position, less certain after turns; the phone only warns."""
    planned = WALK | {"state": "planned", "plan": {"id": 1, "goal": {"x": 3.0, "y": 2.0}, "length_m": 2.24},
                      "pose_source": "odom", "odom_uncertainty_m": 0.2, "odom_turned_deg": 360, "warning": None}  # fmt: skip
    walking = planned | {"state": "walking", "progress": {"along_m": 1.12, "length_m": 2.24, "seconds": 4.2},
                         "warning": "the phone's position jumped: the phone and the odometry moved 2.00 m apart in 0.1 s"}  # fmt: skip
    a, b = run([["walkWords", planned, None], ["walkWords", walking, None]])
    assert a["line"].endswith("Position from the odometry, up to 0.20 m off after 360° turned.")
    assert "Warning: The phone's position jumped" in b["line"]
