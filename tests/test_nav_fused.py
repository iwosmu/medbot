"""Tests for the fused robot pose (src/medbot/nav/fused.py): EKF predict/correct, limited-tracking weight,
gap bridging and its bounds (2 s / 1 m at half speed), front_m freshness with higher-rate odometry,
RealWalk integration, and no change without --robot-odom."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot import phonepose as pp
from medbot.app import create_app
from medbot.drive import Driver
from medbot.lite3 import FullStick, Lite3Link
from medbot.nav.floor import FloorMap
from medbot.nav.follower import Follower, Limits
from medbot.nav.fused import BRIDGE_SPEED, GAP_M, GAP_S, FusedPose, FusedSource
from medbot.nav.odom import RobotOdom
from medbot.nav.phone import PhoneMount, encode
from medbot.nav.pose import Pose2D
from medbot.nav.walk import RealWalk, WalkRules

SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"
BASE = "http://127.0.0.1:8000"


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


def yaw_quat(yaw: float) -> tuple[float, float, float, float]:
    """ARKit quaternion for a level camera facing `yaw` in the map frame (floor yaw = 0 -> +X)."""
    # Camera looks along -z in ARKit; map +X = ARKit +X, map +Y = ARKit -Z.
    # For yaw = 0 (facing +X), rotate -Z to +X: -90 deg around +Y.
    a = yaw - math.pi / 2
    return (0.0, math.sin(a / 2), 0.0, math.cos(a / 2))


def tilted_quat(pitch_rad: float) -> tuple[float, float, float, float]:
    """ARKit quaternion pitched up by pitch_rad (around local X)."""
    return (math.sin(pitch_rad / 2), 0.0, 0.0, math.cos(pitch_rad / 2))


class Harness:
    def __init__(self, *, place_odom: bool = True, scale: float = 1.0):
        self.clock = Clock()
        self.phone = pp.PhonePose(pp.listen("127.0.0.1:0"), clock=self.clock)
        self.odom = RobotOdom(clock=self.clock, scale=scale)
        self.fused = FusedPose(self.phone, self.odom, PhoneMount(), clock=self.clock)
        self.source = FusedSource(self.fused)
        self.seq = 0
        # Seed initial phone pose and place both phone and odometry at (1.0, 2.0, 0.0).
        self.send_phone(0.0, 0.0, 0.0, front=5.0)
        self.phone.tracker.set_alignment(1.0, 2.0, 0.0, None, self.clock.t)
        self.send_odom(0.0, 0.0, 0.0, iyaw=0.0, z=0.35)
        if place_odom:
            self.odom.set_alignment(1.0, 2.0, 0.0, self.clock.t)
        self.fused.update()

    def close(self) -> None:
        self.phone.sock.close()

    def send_phone(self, x: float, y: float, yaw: float = 0.0, *, track: str = "normal", front: float | None = 5.0, q=None) -> None:
        """Send a phone pose at floor (x, y, yaw) in ARKit session coordinates."""
        self.seq += 1
        quat = yaw_quat(yaw) if q is None else q
        data = encode(self.seq, SESSION, self.clock.t, (x, 0.45, -y), quat, track=track, front=front)
        self.phone.tracker.feed(data, self.clock.t, "127.0.0.1:50000")

    def send_odom(self, x: float, y: float, yaw: float = 0.0, *, iyaw: float | None = None, z: float = 0.35, st: float | None = None) -> None:
        self.seq += 1
        row = {"n": self.seq, "st": self.clock.t if st is None else st, "x": x, "y": y, "z": z, "yaw": yaw, "vx": 0.0, "vy": 0.0, "wz": 0.0}
        if iyaw is not None:
            row["iyaw"] = iyaw
        self.odom.feed(json.dumps(row), self.clock.t)


@pytest.fixture
def rig():
    h = Harness()
    yield h
    h.close()


# --- 1. EKF predict + correct & IMU yaw --------------------------------------------------


def test_odometry_and_imu_predict_between_phone_fixes(rig: Harness):
    snap0 = rig.fused.snapshot()
    assert snap0["ok"] is True and snap0["source"] == "phone"
    assert snap0["x"] == pytest.approx(1.0, abs=0.01) and snap0["y"] == pytest.approx(2.0, abs=0.01)

    # Robot steps 0.30 m forward and turns +0.20 rad via IMU (while odom yaw lags at 0.05 rad).
    rig.clock.t += 0.1
    rig.send_odom(0.30, 0.0, 0.05, iyaw=0.20)
    snap1 = rig.fused.snapshot()
    assert snap1["source"] == "phone"  # phone fix is only 0.1 s old
    assert snap1["x"] == pytest.approx(1.30, abs=0.02)
    assert snap1["yaw"] == pytest.approx(0.20, abs=0.02)  # IMU yaw used over odom yaw


def test_limited_tracking_is_weighted_weaker_than_normal():
    """Limited tracking uses LIMITED_TIMES (4x) larger sigma so it pulls the filter far less than a normal fix."""
    # Compare two identical harnesses where odometry moves +0.30 m and a phone fix claims +0.50 m (+0.20 m error).
    h_norm, h_lim = Harness(), Harness()
    try:
        for h, track in ((h_norm, "normal"), (h_lim, "limited:insufficient_features")):
            h.clock.t += 0.2
            h.send_odom(0.30, 0.0, 0.0, iyaw=0.0)
            h.fused.update()
            h.clock.t += 0.05
            h.send_phone(0.50, 0.0, 0.0, track=track)
            h.fused.update()

        s_norm = h_norm.fused.snapshot()
        s_lim = h_lim.fused.snapshot()
        assert s_norm["source"] == "phone"
        assert s_lim["source"] == "odometry"  # limited fix does not count as a good phone fix
        # Normal fix pulls strongly toward 1.50; limited fix stays much closer to the odometry prediction (1.30).
        assert abs(s_norm["x"] - 1.50) < abs(s_lim["x"] - 1.50)
        assert s_lim["x"] < s_norm["x"] - 0.05
    finally:
        h_norm.close()
        h_lim.close()


def test_not_available_tracking_is_ignored_and_not_level_does_not_pull_heading(rig: Harness):
    # Tilt camera 75 deg up -> not level: position updates, heading sigma is pi so yaw stays near 0.
    rig.clock.t += 0.2
    rig.send_odom(0.20, 0.0, 0.0, iyaw=0.0)
    rig.fused.update()
    rig.clock.t += 0.05
    rig.send_phone(0.20, 0.0, q=tilted_quat(math.radians(75)))
    snap = rig.fused.snapshot()
    assert snap["source"] == "odometry" and "up or down" in (snap["why"] or "")
    assert abs(snap["yaw"]) < 0.05

    # not_available is ignored completely (filter estimate unchanged except time).
    before_x = snap["x"]
    rig.clock.t += 0.1
    rig.send_phone(5.0, 5.0, track="not_available")
    after = rig.fused.snapshot()
    assert after["x"] == pytest.approx(before_x, abs=0.01)


# --- 2. Gap bridging and its bounds (GAP_S = 2.0 s, GAP_M = 1.0 m, BRIDGE_SPEED = 0.5) ---


def test_gap_bridge_by_time_and_recovery_before_bound(rig: Harness):
    # Phone goes silent -> after PHONE_STALE_S (0.5 s), enters odometry bridge at half speed.
    for i in range(1, 16):  # up to 1.5 s (< GAP_S = 2.0 s), walking 0.45 m (< GAP_M = 1.0 m)
        rig.clock.t += 0.1
        rig.send_odom(0.03 * i, 0.0, 0.0, iyaw=0.0)
        rig.fused.update()
    sample = rig.source.latest()
    snap = rig.fused.snapshot()
    assert snap["source"] == "odometry" and snap["ok"] is True
    assert sample is not None and sample.ok is True and sample.speed == pytest.approx(BRIDGE_SPEED)
    assert rig.source.over() is None

    # Phone comes back normal before GAP_S -> immediately returns to "phone", dead_m resets, full speed.
    rig.clock.t += 0.1
    rig.send_phone(0.45, 0.0, 0.0)
    sample2 = rig.source.latest()
    snap2 = rig.fused.snapshot()
    assert snap2["source"] == "phone" and snap2["dead_m"] == 0.0
    assert sample2 is not None and sample2.ok is True and sample2.speed == 1.0


def test_gap_bridge_ends_at_time_bound(rig: Harness):
    # Walk slowly (0.2 m total) while phone is silent past GAP_S (2.0 s).
    for i in range(1, 22):  # 2.1 s > GAP_S
        rig.clock.t += 0.1
        rig.send_odom(0.01 * i, 0.0, 0.0, iyaw=0.0)
        rig.fused.update()
    snap = rig.fused.snapshot()
    assert snap["source"] == "none" and snap["ok"] is False
    assert f"{GAP_S:.0f} s" in (snap["why"] or "")
    sample = rig.source.latest()
    assert sample is not None and sample.ok is False
    assert rig.source.over() is not None


def test_gap_bridge_ends_at_distance_bound(rig: Harness):
    # Walk > GAP_M (1.0 m) within 1.0 s (< GAP_S) while phone is silent -> stops at distance bound.
    for i in range(1, 12):  # 1.1 s, 1.10 m > GAP_M
        rig.clock.t += 0.1
        rig.send_odom(0.10 * i, 0.0, 0.0, iyaw=0.0)
        rig.fused.update()
    snap = rig.fused.snapshot()
    assert snap["source"] == "none" and snap["ok"] is False
    assert f"{GAP_M:.1f} m" in (snap["why"] or "")
    assert rig.source.over() is not None


def test_gap_bridge_requires_fresh_placed_standing_odometry():
    h = Harness(place_odom=False)  # odometry NOT placed on the map
    try:
        h.clock.t += 0.6  # phone now stale
        h.send_odom(0.05, 0.0, 0.0, iyaw=0.0)
        snap = h.fused.snapshot()
        assert snap["source"] == "none" and "cannot bridge" in (snap["why"] or "")
    finally:
        h.close()


def test_follower_halves_speed_on_odometry_bridge(rig: Harness):
    """Follower multiplies its commanded velocity by PoseSample.speed (0.5 on an odometry bridge)."""
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False)
    sent: list[tuple[float, float, float]] = []
    link.send = lambda vx, vy, yaw: (sent.append((vx, vy, yaw)), True)[1]
    link.stop = lambda: True
    driver = Driver(link)
    anchor = rig.source.anchor()
    assert anchor is not None
    follower = Follower(driver, rig.source, anchor, [(1.0, 2.0), (4.0, 2.0)], limits=Limits(vx=0.3, vy=0.0, yaw=0.3), clock=rig.clock)
    assert follower.start() is None

    # First step on phone -> full forward speed (0.3 / 0.6 = 0.5 stick).
    assert follower.step() is None
    phone_vx = follower.sent[0]
    assert phone_vx == pytest.approx(0.3, abs=0.02)

    # Phone goes silent for 0.6 s while odometry keeps coming -> bridge at BRIDGE_SPEED (0.5 -> 0.15 m/s).
    for i in range(1, 7):
        rig.clock.t += 0.1
        rig.send_odom(0.02 * i, 0.0, 0.0, iyaw=0.0)
    assert follower.step() is None
    bridge_vx = follower.sent[0]
    assert bridge_vx == pytest.approx(0.3 * BRIDGE_SPEED, abs=0.02)
    follower.halt("done")


def test_front_m_stays_fresh_when_odometry_arrives_after_phone(rig: Harness):
    """Regression: a 79 Hz odometry line arriving 20 ms after a phone pose must not blank out single-number front_m."""
    rig.clock.t += 0.05
    rig.send_phone(0.0, 0.0, 0.0, front=4.2)
    rig.fused.update()
    rig.clock.t += 0.02
    rig.send_odom(0.01, 0.0, 0.0, iyaw=0.0)
    sample = rig.source.latest()
    assert sample is not None and sample.ok is True
    assert sample.front_m == pytest.approx(4.2)

    # Once the phone pose itself is stale (> PHONE_STALE_S), front_m becomes None even if odometry is fresh.
    rig.clock.t += 0.6
    rig.send_odom(0.05, 0.0, 0.0, iyaw=0.0)
    sample_stale = rig.source.latest()
    assert sample_stale is not None and sample_stale.front_m is None


# --- 3. No change without --robot-odom, and /api/pose + RealWalk wiring ------------------


def test_no_change_without_robot_odom():
    clock = Clock()
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"), clock=clock)
    try:
        link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False)
        app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, phone=phone, robot=None)
        with TestClient(app, base_url=BASE) as client:
            pose = client.get("/api/pose").json()
            assert pose["phone"] is not None and pose["robot"] is None and pose["fused"] is None
            walk = client.get("/api/walk").json()["walk"]
            assert walk["pose_source"] == "phone"
    finally:
        phone.sock.close()


def test_with_phone_and_robot_odom_api_pose_and_walk_use_fused(rig: Harness):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False)
    app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, phone=rig.phone, robot=rig.odom)
    with TestClient(app, base_url=BASE) as client:
        pose = client.get("/api/pose").json()
        assert pose["fused"] is not None and pose["fused"]["source"] == "phone" and pose["fused"]["ok"] is True
        walk = client.get("/api/walk").json()["walk"]
        assert walk["pose_source"] == "fused"


async def test_real_walk_refuses_plan_on_bridge_and_stops_when_bridge_exceeds_bound(rig: Harness):
    import numpy as np

    floor = FloorMap(np.ones((80, 80), dtype=bool), np.zeros((80, 80), dtype=bool), 0.1, (-2.0, -2.0), "open")
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False)
    driver = Driver(link)
    walk = RealWalk(driver, floor, rig.phone, rig.odom, WalkRules(allowed=True), clock=rig.clock, fused=rig.fused)
    assert walk.walk_on() is walk.fused

    # Plan succeeds while phone is fresh and normal.
    plan = await walk.make_plan(2.5, 2.0)
    assert plan["length_m"] > 1.0

    # Once phone goes silent (odometry bridge), plan is refused.
    rig.clock.t += 0.6
    rig.send_odom(0.05, 0.0, 0.0, iyaw=0.0)
    with pytest.raises(Exception):
        await walk.make_plan(2.5, 2.0)

    # Past GAP_S, walk.check() immediately flags LOST_POSE via fused.over().
    rig.clock.t += 2.0
    rig.send_odom(0.10, 0.0, 0.0, iyaw=0.0)
    walk.owner_heard = rig.clock.t
    checked = walk.check()
    assert checked is not None and "no pose to walk on" in checked[0]
