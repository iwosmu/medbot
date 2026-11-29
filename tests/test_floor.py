"""The floor you can drive on: the real watchdog on real UDP, a simulated robot behind it."""

import json
import socket
import threading
import time
import urllib.request

import pytest

from medbot.floor import FloorRelay, coverage, serve_picture
from medbot.lite3 import WAIT, FullStick, Lite3Link
from medbot.sim import wd


@pytest.fixture
def started():
    """Start a FloorRelay in a thread; stop and close it after the test."""
    made = []

    def start(**options) -> FloorRelay:
        relay = FloorRelay(("127.0.0.1", 0), **options)
        running = [True]
        thread = threading.Thread(target=relay.serve, args=(lambda: running[0],), daemon=True)
        thread.start()
        made.append((relay, running, thread))
        return relay

    yield start
    for relay, running, thread in made:
        running[0] = False
        thread.join(2)
        relay.close()


def link_to(relay: FloorRelay) -> Lite3Link:
    return Lite3Link("127.0.0.1", relay.address[1], FullStick(0.6, 0.3, 1.0), relay=True, insecure=True)


def test_coverage_is_an_edge_or_a_dead_strip():
    wall = coverage(edge=2.0, strip=0.0)
    assert wall(1.9, 0) and not wall(2.1, 0) and not wall(9.0, 0)
    gap = coverage(edge=2.0, strip=1.0)
    assert gap(1.9, 0) and not gap(2.5, 0) and gap(3.1, 0)


def test_walk_out_of_coverage_and_come_back_on_real_sockets(started):
    relay = started(covered=coverage(edge=0.2, strip=0.0), pause_s=0.3, back_gain=1.0, ramp_s=0.0)  # this floor walks backwards as far as asked, at once
    link = link_to(relay)
    furthest, deadline = 0.0, time.monotonic() + 6
    while relay.dog.state != wd.WAIT and time.monotonic() < deadline:
        link.send(1, 0, 0)  # the key is held the whole time
        furthest = max(furthest, relay.floor.x)
        time.sleep(0.1)
    assert relay.dog.state == wd.WAIT
    assert furthest > 0.2  # it left the coverage
    assert relay.floor.x < 0.2  # and it is inside again
    link.ping()
    time.sleep(0.1)
    assert link.heard and link.robot_state == WAIT
    pose = relay.pose()
    assert pose["state"] == "wait" and pose["linked"] is True and len(pose["track"]) > 2
    link.close()


def test_cut_stages_a_lost_link_wherever_the_robot_is(started):
    relay = started(covered=coverage(edge=100.0, strip=0.0))
    link = link_to(relay)
    link.ping()
    time.sleep(0.1)
    assert link.heard_within(0.3)
    relay.cut = True
    time.sleep(0.35)
    link.ping()
    time.sleep(0.1)
    assert not link.heard_within(0.3)
    assert relay.pose()["linked"] is False
    link.close()


def test_forward_passes_the_watchdogs_frames_on(started):
    robot = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    robot.bind(("127.0.0.1", 0))
    robot.settimeout(0.5)
    relay = started(covered=coverage(edge=100.0, strip=0.0), forward=robot.getsockname())
    link = link_to(relay)
    link.send(1, 0, 0)
    assert robot.recv(64) == wd.SIMPLE.pack(wd.HEARTBEAT, 1, 0)
    assert relay.forward_error is None
    link.close()
    robot.close()


def test_forward_refuses_off_the_robots_network(started):
    # 192.0.2.0/24 is TEST-NET-1: this laptop never sends from it.
    relay = started(covered=coverage(edge=100.0, strip=0.0), forward=("192.0.2.1", 43893))
    link = link_to(relay)
    link.send(1, 0, 0)
    time.sleep(0.1)
    assert "not on the robot's network" in relay.forward_error
    assert relay.floor.x == 0.0  # and the guess of the robot's place does not move either
    link.close()


def test_the_picture_page_and_its_data(started):
    relay = started(covered=coverage(edge=2.0, strip=1.0))
    server = serve_picture(relay, port=0, edge=2.0, strip=1.0)
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        assert b"<canvas" in urllib.request.urlopen(base + "/").read()
        pose = json.load(urllib.request.urlopen(base + "/pose.json"))
        assert pose["edge"] == 2.0 and pose["strip"] == 1.0
        assert pose["state"] == "drive" and pose["x"] == 0.0
    finally:
        server.shutdown()
        server.server_close()


def walking_back(relay: FloorRelay, link: Lite3Link) -> None:
    """Walk, cut the link by hand, and wait until the watchdog walks the robot back."""
    for _ in range(5):
        link.send(1, 0, 0)
        time.sleep(0.1)
    relay.cut = True
    deadline = time.monotonic() + 3
    while not (relay.dog.state == wd.BACK and relay.dog.moving) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert relay.dog.state == wd.BACK and relay.dog.moving


def test_with_the_real_robot_stop_gets_through_a_staged_loss(started):
    # The real wifi is up in the staged set-up: the page's STOP must not be lost with the staged link.
    robot = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    robot.bind(("127.0.0.1", 0))
    robot.settimeout(0.2)
    relay = started(covered=coverage(edge=100.0, strip=0.0), forward=robot.getsockname(), pause_s=0.2)
    link = link_to(relay)
    walking_back(relay, link)
    link.stop()
    time.sleep(0.2)
    assert not relay.dog.moving and relay.dog.state == wd.WAIT
    assert relay.linked  # the staging is over, so the page hears the watchdog and can ask
    got = []
    try:
        while True:
            got.append(robot.recv(64))
    except TimeoutError:
        pass
    assert got[-len(wd.stop_frames()):] == wd.stop_frames()
    link.close()
    robot.close()


def test_in_simulation_a_stop_does_not_get_through_a_lost_link(started):
    # Without a real robot the loss is meant to be like a real one: nothing reaches the robot.
    relay = started(covered=coverage(edge=100.0, strip=0.0), pause_s=0.2, record_s=10.0)
    link = link_to(relay)
    walking_back(relay, link)
    link.stop()
    time.sleep(0.15)
    assert relay.dog.state == wd.BACK
    assert not relay.linked
    link.close()
