"""Tests for odometry-steered walk back (onboard/medbot_watchdog.py --odom-link, onboard/odom_bridge.py,
medbot.sim.OdomFeed, medbot.floor.FloorRelay, and medbot.twin.recovery)."""

from __future__ import annotations

import importlib.util
import math
import socket
import struct
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot import sim
from medbot.app import create_app
from medbot.floor import FloorRelay, coverage
from medbot.lite3 import FullStick, Lite3Link
from medbot.sim import JETSON, Floor, OdomPort, SimRun, wd
from medbot.twin.sim import Twin

from test_twin_proof import house, write_map

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"


def load_odom_bridge():
    spec = importlib.util.spec_from_file_location("odom_bridge", ROOT / "onboard" / "odom_bridge.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def drive_and_lose(back_gain: float = 1.2, lag_s: float = 0.3, *, odom_hz: float | None = 25.0,
                   odom_delay_s: float = 0.04, odom_scale: float = 1.0, odom_noise: float = 0.0,
                   curve: float = 0.0, walk_m: float = 2.47, **wd_opts) -> SimRun:
    floor = Floor(lag_s=lag_s, back_gain=back_gain, odom_scale=odom_scale, odom_noise=odom_noise, seed=0)
    run = SimRun(floor, lambda x, y: True, odom_hz=odom_hz, odom_delay_s=odom_delay_s, **wd_opts)
    run.idle(1.0)
    run.drive(walk_m / 0.3, vx=0.3, yaw=curve)
    run.cut = True
    for _ in range(200):
        run.idle(0.5)
        if run.dog.state == wd.WAIT:
            break
    return run


# --- 1. Odometry mode ends at the start, never overshooting past it ----------------------


@pytest.mark.parametrize("back_gain", [1.0, 1.14, 1.2, 1.35])
@pytest.mark.parametrize("lag_s", [0.0, 0.3])
def test_odometry_walk_back_ends_at_start_not_past_it(back_gain, lag_s):
    run = drive_and_lose(back_gain=back_gain, lag_s=lag_s, odom_hz=25.0)
    assert run.dog.state == wd.WAIT
    assert run.dog.back_mode == "odometry"
    # Never past the start (x < -0.02 would be overshoot), and ends within 5 cm of x = 0.
    assert -0.02 <= run.floor.x <= 0.05
    assert abs(run.floor.y) < 0.05


def test_odometry_walk_back_retraces_a_curve_accurately():
    run = drive_and_lose(back_gain=1.35, lag_s=0.3, curve=0.15, odom_hz=25.0, odom_scale=1.05, odom_noise=0.005)
    assert run.dog.state == wd.WAIT
    assert run.dog.back_mode == "odometry"
    assert math.hypot(run.floor.x, run.floor.y) < 0.15


# --- 2. Fallback to velocity record: stale, jump, restart --------------------------------


def test_stale_odometry_falls_back_before_and_during_walk_back():
    # (a) Odometry cuts before the link loss -> starts directly in velocity record mode.
    floor = Floor(lag_s=0.3, back_gain=1.2)
    run = SimRun(floor, lambda x, y: True, odom_hz=25.0)
    run.idle(1.0)
    run.drive(4.0, vx=0.3)
    run.odom.cut = True
    run.drive(1.0, vx=0.3)
    run.cut = True
    run.idle(3.0)
    assert run.dog.back_mode == "velocity record"

    # (b) Odometry cuts MID walk-back -> starts in odometry mode, then falls back cleanly to velocity record.
    floor2 = Floor(lag_s=0.3, back_gain=1.2)
    run2 = SimRun(floor2, lambda x, y: True, odom_hz=25.0)
    run2.idle(1.0)
    run2.drive(8.0, vx=0.3)
    run2.cut = True
    run2.idle(4.0)  # in leg 1 by odometry
    assert run2.dog.back_mode == "odometry"
    run2.odom.cut = True
    for _ in range(120):
        run2.idle(0.5)
        if run2.dog.state == wd.WAIT:
            break
    assert run2.dog.state == wd.WAIT
    assert run2.dog.back_mode == "velocity record"
    assert floor2.x > -0.10  # did not overshoot badly


def test_odometry_jump_voids_path_and_falls_back_to_velocity_record():
    floor = Floor(lag_s=0.3, back_gain=1.2)
    run = SimRun(floor, lambda x, y: True, odom_hz=25.0)
    run.idle(1.0)
    run.drive(3.0, vx=0.3)
    assert run.dog.path_ok is True
    # Inject a 1.0 m position jump in the odometry frame -> path voided immediately.
    run.odom.seq += 1
    run.dog.on_odom(wd.odom_datagram(run.odom.seq, run.t, floor.x + 1.0, floor.y, floor.heading), JETSON)
    assert run.dog.path_ok is False and run.dog.odom_jumps >= 1
    assert "jumped" in (run.dog.path_why or "")
    run.cut = True
    run.idle(3.0)
    assert run.dog.back_mode == "velocity record"


@pytest.mark.parametrize("initial_packets", [5, 60])
def test_odometry_bridge_restart_at_seq_1_voids_path(initial_packets):
    """Regression: bridge restarting at seq=1 must be detected both after many packets AND when odom_seq < 16."""
    t = [100.0]
    dog = wd.Watchdog(None, ("10.0.0.9", 43893), clock=lambda: t[0], sock=OdomPort(), walk_back=True, odom_sock=OdomPort())
    dog.sock.sendto = lambda *a: None
    # Feed initial odometry packets + a short walk so record and path exist.
    for seq in range(1, initial_packets + 1):
        t[0] += 0.04
        dog.on_odom(wd.odom_datagram(seq, t[0], 0.01 * seq, 0.0, 0.0, z=0.32), JETSON)
        if seq == 2:
            dog.on_datagram(wd.VELOCITY.pack(wd.VX, 8, 1, 0.3), ("10.0.0.2", 5000))
        dog.tick()
    assert dog.record and dog.path_ok is True

    # Bridge restarts right away (< 1 s) and sends seq=1 with a new stamp -> path voided immediately!
    t[0] += 0.04
    dog.on_odom(wd.odom_datagram(1, t[0], 0.01 * initial_packets, 0.0, 0.0, z=0.32), JETSON)
    assert dog.path_ok is False and dog.odom_jumps == 1
    assert "restarted" in (dog.path_why or "")


# --- 3. Record dropped at lie-down & cleared on 5 s rest ---------------------------------


def test_record_dropped_when_body_z_drops_on_lie_down():
    t = [100.0]
    dog = wd.Watchdog(None, ("10.0.0.9", 43893), clock=lambda: t[0], sock=OdomPort(), walk_back=True, odom_sock=OdomPort())
    dog.sock.sendto = lambda *a: None
    seq = 0
    for step in range(25):
        t[0] += 0.04
        seq += 1
        dog.on_odom(wd.odom_datagram(seq, t[0], 0.01 * step, 0.0, 0.0, z=0.32), JETSON)
        if step < 15:
            dog.on_datagram(wd.VELOCITY.pack(wd.VX, 8, 1, 0.3), ("10.0.0.2", 5000))
        else:
            dog.on_datagram(wd.VELOCITY.pack(wd.VX, 8, 1, 0.0), ("10.0.0.2", 5000))
        dog.tick()
    assert len(dog.record) > 0 and len(dog.path) > 1

    # Robot lies down: z drops by 0.25 m (> ODOM_LIE_M = 0.15 m) -> both record and path dropped!
    t[0] += 0.04
    seq += 1
    dog.on_odom(wd.odom_datagram(seq, t[0], 0.25, 0.0, 0.0, z=0.07), JETSON)
    assert len(dog.record) == 0 and len(dog.path) == 0


def test_record_dropped_when_stand_sit_sent_with_odom_link():
    t = [100.0]
    dog = wd.Watchdog(None, ("10.0.0.9", 43893), clock=lambda: t[0], sock=OdomPort(), walk_back=True, odom_sock=OdomPort())
    dog.sock.sendto = lambda *a: None
    seq = 0
    for step in range(15):
        t[0] += 0.04
        seq += 1
        dog.on_odom(wd.odom_datagram(seq, t[0], 0.01 * step, 0.0, 0.0, z=0.32), JETSON)
        dog.on_datagram(wd.VELOCITY.pack(wd.VX, 8, 1, 0.3), ("10.0.0.2", 5000))
        dog.tick()
    # Stop walking first (STAND_SIT is dropped while moving), then send STAND_SIT -> record dropped.
    dog.on_datagram(wd.VELOCITY.pack(wd.VX, 8, 1, 0.0), ("10.0.0.2", 5000))
    assert len(dog.record) > 0
    dog.on_datagram(wd.SIMPLE.pack(wd.STAND_SIT, 0, 0), ("10.0.0.2", 5000))
    assert len(dog.record) == 0 and len(dog.path) == 0


def test_rest_clears_both_record_and_path():
    """Regression: 5 s standing rest with link up clears self.path along with self.record."""
    t = [100.0]
    dog = wd.Watchdog(None, ("10.0.0.9", 43893), clock=lambda: t[0], sock=OdomPort(), walk_back=True, odom_sock=OdomPort(), rest_s=2.0)
    dog.sock.sendto = lambda *a: None
    seq = 0
    for step in range(15):
        t[0] += 0.04
        seq += 1
        dog.on_odom(wd.odom_datagram(seq, t[0], 0.01 * step, 0.0, 0.0, z=0.32), JETSON)
        dog.on_datagram(wd.VELOCITY.pack(wd.VX, 8, 1, 0.3), ("10.0.0.2", 5000))
        dog.tick()
    dog.on_datagram(wd.VELOCITY.pack(wd.VX, 8, 1, 0.0), ("10.0.0.2", 5000))
    assert len(dog.record) > 0 and len(dog.path) > 1
    for _ in range(70):  # 2.8 s standing with link up (> rest_s = 2.0 s)
        t[0] += 0.04
        seq += 1
        dog.on_odom(wd.odom_datagram(seq, t[0], 0.15, 0.0, 0.0, z=0.32), JETSON)
        dog.on_datagram(wd.PING, ("10.0.0.2", 5000))
        dog.tick()
    assert len(dog.record) == 0 and len(dog.path) == 0 and dog.path_ok is True


# --- 4. Options, odom_from filter, odom_bridge wire format, FloorRelay, and Twin ---------


def test_odom_link_options_and_host_filter():
    with pytest.raises(SystemExit):
        wd.options(["--odom-link", "127.0.0.1:43992"])  # requires --walk-back
    a = wd.options(["--walk-back", "--odom-link", "127.0.0.1:43992", "--odom-from", "192.168.5.100", "--odom-stale-ms", "400"])
    assert a.odom_link == "127.0.0.1:43992" and a.odom_from == "192.168.5.100" and a.odom_stale_ms == 400

    t = [100.0]
    dog = wd.Watchdog(None, ("10.0.0.9", 43893), clock=lambda: t[0], sock=OdomPort(), walk_back=True, odom_sock=OdomPort(), odom_from="192.168.5.100")
    dog.on_odom(wd.odom_datagram(1, 1.0, 0.0, 0.0, 0.0), ("10.0.0.99", 43992))  # wrong host -> rejected
    assert dog.odom is None and dog.odom_bad == 1
    dog.on_odom(b"bad", ("192.168.5.100", 43992))  # bad size
    dog.on_odom(wd.odom_datagram(2, float("nan"), 0.0, 0.0, 0.0), ("192.168.5.100", 43992))  # NaN stamp
    assert dog.odom is None and dog.odom_bad == 3
    dog.on_odom(wd.odom_datagram(3, 1.0, 0.5, -0.2, 0.1, z=0.33), ("192.168.5.100", 43992))
    assert dog.odom == (0.5, -0.2, 0.1, 0.33) and dog.odom_count == 1


def test_odom_bridge_datagram_matches_watchdog_unpack():
    bridge = load_odom_bridge()
    frame = bridge.datagram(42, 123.45, 1.25, -0.75, 0.32, 0.5, flags=bridge.ODOM_YAW_IMU)
    assert len(frame) == wd.ODOM.size == 56
    assert wd.ODOM.unpack(frame) == (wd.ODOM_MAGIC, 1, wd.ODOM_YAW_IMU, 0, 42, 123.45, 1.25, -0.75, 0.32, 0.5)


def test_twin_recovery_with_odom_walks_back_by_odometry(tmp_path):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.6, 0.3, 1.0), auto_mode=False)
    app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, map_file=write_map(tmp_path, house()), data_dir=tmp_path / "m")
    with TestClient(app, base_url=BASE) as client:
        twin: Twin = app.state.twin_hub.twin
        cfg = client.post("/api/twin/recovery/config", json={"walk_back": True, "odom": True}).json()
        assert cfg["enabled"] is True and cfg["odom"] is True
        start_x, start_y = twin.pose.x, twin.pose.y
        t = twin._clock
        for _ in range(10):  # let initial odometry arrive while standing
            t += 0.05
            twin.advance(t)
        assert client.post("/api/twin/goto", json={"x": 1.2, "y": 2.5}).json()["t"] == "path"
        for _ in range(120):
            t += 0.05
            twin.advance(t)
        assert twin.odometer > 1.2
        client.post("/api/twin/recovery/config", json={"cut": True})
        for _ in range(600):
            t += 0.05
            twin.advance(t)
            if twin.recovery.state == "wait":
                break
        rec = client.get("/api/twin/recovery").json()
        assert rec["state"] == "wait" and rec["back_by"] == "odometry"
        # Ended very close to where it started!
        assert math.hypot(twin.pose.x - start_x, twin.pose.y - start_y) < 0.15
