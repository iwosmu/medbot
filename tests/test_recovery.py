"""medbot's side of a lost link: it follows the watchdog's state and does not drive into silence.

The watchdog here is a stand-in that only acks, with the state the test sets.
The real one is tried in tests/test_watchdog.py and tests/test_walk_back_sim.py.
"""

import asyncio
import json
import socket
import struct
import time

import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.drive import Busy, Driver, NotWaiting
from medbot.events import Events
from medbot.lite3 import ACK, ACK_MAGIC, BACK, DRIVE, LISTEN, MANUAL_MODE, PROBE, WAIT, FullStick, Lite3Link, command, simple


class FakeRelay:
    """A watchdog that only acks, with the state the test sets."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.link = Lite3Link("127.0.0.1", self.sock.getsockname()[1], FullStick(0.3, 0.15, 0.5), auto_mode=True, relay=True)
        self.count = 0

    def answer(self, state) -> list[bytes]:
        """Ack everything that came, and return it."""
        got = []
        while True:
            try:
                data, sender = self.sock.recvfrom(64)
            except TimeoutError:
                return got
            got.append(data)
            self.count += 1
            self.sock.sendto(ACK.pack(ACK_MAGIC, 1, 0, state, self.count), sender)


@pytest.fixture
def relay():
    r = FakeRelay()
    yield r
    r.sock.close()
    r.link.close()


def driver(relay, state=DRIVE):
    d = Driver(relay.link)
    me = object()
    d.take(me)
    relay.link.ping()
    relay.answer(state)
    return d, me


def test_drives_when_the_watchdog_answers(relay):
    d, me = driver(relay)
    assert d.command(me, 1, 0, 0) is True


def test_refuses_when_the_watchdog_never_answered(relay):
    d = Driver(relay.link)
    me = object()
    d.take(me)
    assert d.command(me, 1, 0, 0) is False
    assert "does not answer" in relay.link.last_error
    assert relay.answer(DRIVE) == []


def test_stops_and_refuses_when_the_acks_stop(relay):
    d, me = driver(relay)
    d.command(me, 1, 0, 0)
    relay.answer(DRIVE)
    assert relay.link.heard_within(0.5)  # reads the acks now; none come after this
    time.sleep(0.6)
    assert d.command(me, 1, 0, 0) is False
    assert not d.moving
    assert relay.answer(DRIVE) == command(0.0, 0.0, 0.0) * 3 + [simple(MANUAL_MODE)]


def test_refuses_while_the_robot_waits_for_an_answer(relay):
    d, me = driver(relay, WAIT)
    assert d.command(me, 1, 0, 0) is False
    assert "waits for your answer" in relay.link.last_error


def test_resume_and_probe_reach_the_watchdog(relay):
    d, me = driver(relay, WAIT)
    assert d.resume()
    assert d.probe(1, 0, 5)
    assert relay.answer(WAIT) == [b"MBWDresu", struct.pack("<8sdddd", b"MBWDprob", 0.3, 0.0, -0.0, 5.0)]


def test_answers_are_refused_when_nothing_was_asked(relay):
    d, me = driver(relay, DRIVE)
    with pytest.raises(NotWaiting):
        d.resume()
    with pytest.raises(NotWaiting):
        d.probe(1, 0, 5)
    waiting, _ = driver(relay, WAIT)
    for bad in (60, 0.5, float("nan"), "5", True):
        with pytest.raises(ValueError):
            waiting.probe(1, 0, bad)
    with pytest.raises(ValueError):
        waiting.probe(0, 0, 5)  # no direction


def test_link_quality_is_the_part_of_datagrams_that_were_acked(relay):
    link = relay.link
    assert link.quality is None  # nothing sent yet
    for _ in range(10):
        link.ping()
    relay.answer(DRIVE)
    assert link.quality == 1.0
    for _ in range(10):
        link.ping()
    relay.sock.recv(64)  # one arrives and is not acked ...
    relay.sock.settimeout(0.0)
    try:
        while True:
            relay.sock.recv(64)  # ... and so are the rest
    except BlockingIOError:
        pass
    assert link.quality == 0.5


def test_status_and_endpoints(relay):
    app = create_app(relay.link, "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        evil = {"Origin": "https://evil.example"}
        assert client.post("/api/recovery/probe", json={"vx": 1, "vy": 0, "seconds": 5}, headers=evil).status_code == 403
        assert client.post("/api/recovery/resume", headers=evil).status_code == 403
        assert client.post("/api/recovery/resume").status_code == 409  # nothing was asked
        relay.answer(WAIT)
        time.sleep(0.3)
        relay.answer(WAIT)  # the pings get WAIT acks
        status = client.get("/api/status").json()
        assert status["recovery"]["state"] == "wait"
        assert client.post("/api/recovery/probe", json={"vx": 1, "vy": 0, "seconds": 500}).status_code == 400
        assert client.post("/api/recovery/probe", json={"vx": 1}).status_code == 400
        assert client.post("/api/recovery/resume").json()["sent"] is True


def test_the_autopilot_does_not_drive_into_silence_either(relay):
    d = Driver(relay.link)
    token = d.engage(lambda why: None)
    assert d.auto_command(token, 0.5, 0, 0) is False  # no ack ever came
    assert "does not answer" in relay.link.last_error
    assert relay.answer(DRIVE) == []


def test_the_autopilot_drives_while_the_watchdog_answers_and_not_while_it_waits(relay):
    d = Driver(relay.link)
    relay.link.ping()
    relay.answer(DRIVE)
    token = d.engage(lambda why: None)
    assert d.auto_command(token, 0.5, 0, 0) is True
    relay.answer(WAIT)  # the watchdog walked back and asks the person
    assert d.auto_command(token, 0.5, 0, 0) is False
    assert not d.moving
    assert "waits for your answer" in relay.link.last_error


def test_a_refused_autopilot_is_ended_for_good(relay):
    """After a walk back and the person's answer, the walker must not walk on by itself."""
    d = Driver(relay.link)
    relay.link.ping()
    relay.answer(DRIVE)
    why = []
    token = d.engage(why.append)
    assert d.auto_command(token, 0.5, 0, 0) is True
    relay.answer(WAIT)  # the watchdog walked back and asks the person
    assert d.auto_command(token, 0.5, 0, 0) is False
    assert why == ["the robot waits for your answer"]
    relay.link.ping()
    relay.answer(DRIVE)  # the person said "stay in teleop"
    assert d.auto_command(token, 0.5, 0, 0) is False  # the old token is dead
    assert relay.answer(DRIVE) == [], "nothing went out"
    again = d.engage(lambda why: None)  # started again on purpose
    assert again is not None and d.auto_command(again, 0.5, 0, 0) is True


def test_an_unknown_watchdog_state_refuses_driving(relay):
    d, me = driver(relay, state=7)  # not DRIVE, BACK, WAIT or PROBE
    assert d.command(me, 0.5, 0, 0) is False
    assert "does not know" in relay.link.last_error
    token = d.engage(lambda why: None)
    assert d.auto_command(token, 0.5, 0, 0) is False
    with pytest.raises(Busy):
        d.stand_sit()
    assert d.command(me, 0, 0, 0) is True  # a stop always goes


def test_the_quality_record_stays_short_when_nobody_reads_it(relay, monkeypatch):
    import medbot.lite3 as lite3

    now = [1000.0]
    monkeypatch.setattr(lite3.time, "monotonic", lambda: now[0])
    link = relay.link
    for _ in range(50):
        link.ping()
    relay.answer(DRIVE)
    link.heard  # reads the acks, as the dead-man's tick does
    now[0] += 10.0  # no page asks for the quality
    link.ping()
    relay.answer(DRIVE)
    link.heard
    assert len(link._sent_at) == 1 and len(link._acks_at) == 1


async def test_link_events_are_written(relay, tmp_path):
    d = Driver(relay.link, tick_s=0.02, events=Events(tmp_path / "e.jsonl"))
    d.start()
    await asyncio.sleep(0.1)
    relay.answer(DRIVE)
    await asyncio.sleep(0.1)
    await asyncio.sleep(1.7)  # no acks: ACK_FRESH_S is 1.5
    relay.answer(WAIT)
    await asyncio.sleep(0.1)
    await d.close()
    lines = [json.loads(line) for line in (tmp_path / "e.jsonl").read_text().splitlines()]
    assert [e["event"] for e in lines] == ["link-heard", "link-silent", "link-heard", "robot-state"]
    assert lines[-1]["state"] == "wait"
    assert all(isinstance(e["t"], float) for e in lines)


async def test_pings_come_fast_while_the_watchdog_is_silent(relay):
    """The watchdog takes the link as back after 3 datagrams in 1 s: fast pings make that quick."""
    d = Driver(relay.link, tick_s=0.02)
    d.start()
    await asyncio.sleep(1.0)  # nothing answers
    silent = len([f for f in relay.answer(DRIVE) if f == b"MBWDping"])

    async def rate(state):
        """Pings a second while the watchdog answers with this state (each answer() waits up to 50 ms)."""
        relay.answer(state)
        await asyncio.sleep(0.3)
        relay.answer(state)
        n, start = 0, time.monotonic()
        for _ in range(20):
            await asyncio.sleep(0.05)
            n += len([f for f in relay.answer(state) if f == b"MBWDping"])
        return n / (time.monotonic() - start)

    walking_back = await rate(BACK)  # one ack is not yet the link for the watchdog: it needs 3
    settled = await rate(DRIVE)
    await d.close()
    assert silent >= 12, silent  # every 50 ms, not every 200 ms
    assert walking_back >= 9, walking_back
    assert settled <= 6.5, settled  # back to every 200 ms


def test_events_that_cannot_be_written_do_not_raise(tmp_path):
    Events(tmp_path / "no-such-folder" / "e.jsonl").write("link-silent")  # the dead-man runs in the same loop


STOP = command(0.0, 0.0, 0.0) * 3 + [simple(MANUAL_MODE)]


def test_stand_sit_is_refused_while_the_watchdog_walks_the_robot_or_waits(relay):
    for state in (BACK, WAIT, PROBE):
        d, _ = driver(relay, state)
        with pytest.raises(Busy):
            d.stand_sit()
    assert relay.answer(DRIVE) == []  # nothing went to the robot
    d, _ = driver(relay, DRIVE)
    assert d.stand_sit() is True


def test_stand_sit_is_refused_while_the_watchdog_is_silent(relay):
    d, _ = driver(relay, DRIVE)
    assert relay.link.heard_within(0.5)  # reads the ack now; none come after this
    time.sleep(0.6)  # no acks: the robot may be on a look, out of reach
    with pytest.raises(Busy):
        d.stand_sit()
    assert relay.answer(DRIVE) == []


def test_stand_sit_endpoint_says_why(relay):
    app = create_app(relay.link, "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        relay.answer(WAIT)
        time.sleep(0.3)
        relay.answer(WAIT)
        r = client.post("/api/stand-sit")
        assert r.status_code == 409 and "waits for your answer" in r.json()["detail"]


def test_closing_the_tab_stops_a_look_and_a_walk_back(relay):
    for state in (PROBE, BACK):
        d, me = driver(relay, state)
        d.leave(me)  # medbot's own `moving` is False here: the watchdog walks the robot
        assert relay.answer(state) == STOP


async def test_shutting_medbot_down_stops_a_look(relay):
    d, me = driver(relay, PROBE)
    await d.close()
    assert relay.answer(PROBE) == STOP


def test_a_look_is_never_faster_than_the_speed_it_was_tried_at(relay):
    relay.link.full_stick = FullStick(0.6, 0.3, 1.0)  # the page's full stick today
    d, me = driver(relay, WAIT)
    assert d.probe(1, 0, 3) and d.probe(-0.25, 0, 3) and d.probe(0, -1, 3)
    looks = [struct.unpack("<8sdddd", frame)[1:3] for frame in relay.answer(WAIT)]
    assert looks == [(0.3, 0.0), (-0.15, 0.0), (0.0, -0.3)]  # 0.3 m/s at most; a slower one is left alone


def leg(state, n):
    """The ack's state field in a walk back: the leg in the high byte."""
    return state | n << 8


def test_the_leg_of_a_walk_back_is_read_from_the_ack(relay):
    d, me = driver(relay, leg(LISTEN, 2))
    relay.link.heard  # reads the ack
    assert relay.link.robot_state == LISTEN and relay.link.robot_leg == 2
    assert d.command(me, 1, 0, 0) is False
    assert "listens for the link" in relay.link.last_error
    with pytest.raises(Busy):
        d.stand_sit()
    relay.link.ping()
    relay.answer(leg(BACK, 3))
    relay.link.heard
    assert relay.link.robot_state == BACK and relay.link.robot_leg == 3


def test_closing_the_tab_in_a_listen_stops_the_robot(relay):
    d, me = driver(relay, leg(LISTEN, 1))
    d.leave(me)  # the listen ends in a leg: the stop goes out
    assert relay.answer(DRIVE) == STOP


async def test_legs_and_listens_are_written_as_events(relay, tmp_path):
    d = Driver(relay.link, tick_s=0.02, events=Events(tmp_path / "e.jsonl"))
    d.start()
    for state in (DRIVE, leg(BACK, 1), leg(LISTEN, 1), leg(BACK, 2), WAIT):
        await asyncio.sleep(0.1)
        relay.answer(state)
    await asyncio.sleep(0.1)
    await d.close()
    lines = [json.loads(line) for line in (tmp_path / "e.jsonl").read_text().splitlines()]
    states = [(e.get("state"), e.get("leg")) for e in lines if e["event"] == "robot-state"]
    assert states == [("back", 1), ("listen", 1), ("back", 2), ("wait", None)]


def test_the_status_says_the_leg(relay):
    app = create_app(relay.link, "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        relay.link.ping()
        relay.answer(leg(BACK, 2))
        assert client.get("/api/status").json()["recovery"] | {"quality": None} == {"state": "back", "leg": 2, "quality": None}
        relay.link.ping()
        relay.answer(leg(LISTEN, 2))
        assert client.get("/api/status").json()["recovery"]["state"] == "listen"


async def test_pings_come_fast_in_a_listen(relay):
    d = Driver(relay.link, tick_s=0.01)
    d.start()
    relay.answer(DRIVE)
    for _ in range(3):
        await asyncio.sleep(0.1)
        relay.answer(leg(LISTEN, 1))
    t0, n0 = time.monotonic(), relay.count
    await asyncio.sleep(1.0)
    relay.answer(leg(LISTEN, 1))
    rate = (relay.count - n0) / (time.monotonic() - t0)
    await d.close()
    assert rate >= 9, rate
