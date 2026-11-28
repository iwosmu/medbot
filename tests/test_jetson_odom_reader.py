"""onboard/jetson_odom_reader.py without ROS: a stand-in rclpy drives its node.

It checks what can be checked on the laptop: the line it prints is the one medbot reads, it
subscribes and never publishes, it stops by itself after --seconds, and it stops when nobody
reads its output. It does not prove the file runs on the Jetson.
"""

import importlib.util
import io
import json
import math
import sys
import types
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from medbot.nav import odom

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location("jetson_odom_reader", ROOT / "onboard" / "jetson_odom_reader.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeRos:
    """Just enough of rclpy: subscriptions, one timer, spin calls the timer until it raises."""

    def __init__(self, ticks=5, feed=None):
        self.subscribed, self.published, self.ticks, self.feed = [], [], ticks, feed or (lambda node, k: None)

    def modules(self):
        ros = self

        class Node:
            def __init__(self, name):
                self.name = name

            def create_subscription(self, kind, topic, callback, depth):
                ros.subscribed.append((kind, topic))
                setattr(self, "_cb_" + topic.strip("/").replace("/", "_"), callback)

            def create_publisher(self, *a):
                ros.published.append(a)

            def create_timer(self, period, callback):
                self._timer = callback

            def destroy_node(self):
                pass

        def spin(node):
            for k in range(ros.ticks):
                ros.feed(node, k)
                node._timer()

        rclpy = types.ModuleType("rclpy")
        rclpy.init, rclpy.shutdown, rclpy.spin = (lambda: None), (lambda: None), spin
        node_mod = types.ModuleType("rclpy.node")
        node_mod.Node = Node
        msgs = {name: types.ModuleType(name) for name in ("nav_msgs.msg", "sensor_msgs.msg", "std_msgs.msg")}
        msgs["nav_msgs.msg"].Odometry, msgs["sensor_msgs.msg"].Imu, msgs["std_msgs.msg"].Float64 = "Odometry", "Imu", "Float64"
        return {"rclpy": rclpy, "rclpy.node": node_mod, "nav_msgs": types.ModuleType("nav_msgs"), "sensor_msgs": types.ModuleType("sensor_msgs"),
                "std_msgs": types.ModuleType("std_msgs"), **msgs}  # fmt: skip


def q_yaw(a):
    return NS(x=0.0, y=0.0, z=math.sin(a / 2), w=math.cos(a / 2))


def standing(node, k):
    odometry = NS(pose=NS(pose=NS(position=NS(x=0.1 * k, y=0.0, z=0.3225), orientation=q_yaw(2.52))),
                  twist=NS(twist=NS(linear=NS(x=0.05, y=0.0), angular=NS(z=0.0))), header=NS(stamp=NS(sec=1435, nanosec=158000000)))  # fmt: skip
    for _ in range(8):
        node._cb_leg_odom2(odometry)
    node._cb_imu_data(NS(orientation=q_yaw(2.52), linear_acceleration=NS(x=0.06, z=9.84), angular_velocity=NS(z=0.001)))
    node._cb_us_publisher_ultrasound_distance(NS(data=0.73))


def run(monkeypatch, ros, argv, stdout):
    for name, module in ros.modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "stdout", stdout)
    return load().main(argv)


def test_it_prints_what_medbot_reads_and_only_subscribes(monkeypatch):
    ros, out = FakeRos(ticks=4, feed=standing), io.StringIO()
    out.close = lambda: None  # keep it readable after main() closes stdout
    assert run(monkeypatch, ros, ["--seconds", "60"], out) == 0
    lines = out.getvalue().splitlines()
    assert len(lines) == 4 and ros.published == []
    assert [topic for _, topic in ros.subscribed] == ["/leg_odom2", "/imu/data", "/us_publisher/ultrasound_distance"]
    o = odom.RobotOdom()
    for k, text in enumerate(lines):
        o.feed(text, 0.1 * k)
    assert o.lines == 4 and o.invalid == 0 and o.standing and o.newest.x == pytest.approx(0.3) and o.newest.yaw == pytest.approx(2.52, abs=1e-3)
    assert json.loads(lines[0])["n"] == 8 and o.newest.us == 0.73


def test_before_any_message_it_prints_only_the_count(monkeypatch):
    out = io.StringIO()
    out.close = lambda: None
    run(monkeypatch, FakeRos(ticks=1), ["--seconds", "60"], out)
    assert out.getvalue().strip() == '{"n": 0}' and not odom.parse(out.getvalue()).has_pose


def test_it_stops_by_itself_after_its_time(monkeypatch):
    out = io.StringIO()
    out.close = lambda: None
    run(monkeypatch, FakeRos(ticks=1000), ["--seconds", "0"], out)  # spin would tick 1000 times
    assert out.getvalue() == ""


def test_it_stops_when_nobody_reads(monkeypatch):
    class Closed(io.StringIO):
        def write(self, s):
            raise BrokenPipeError

    assert run(monkeypatch, FakeRos(ticks=1000), ["--seconds", "60"], Closed()) == 0
