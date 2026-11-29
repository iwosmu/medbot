"""Datagrams from anyone on the wifi: they must not crash the listener or freeze the phone's marker."""

from __future__ import annotations

import json
import uuid

import pytest

from medbot import phonepose as pp

SESSION = str(uuid.uuid4())


def pose(seq: int, session: str = SESSION) -> bytes:
    return json.dumps({"v": 1, "t": "pose", "seq": seq, "session": session, "ts": 1.0, "wall": 1.0,
                       "p": [0.0, 0.0, 0.0], "q": [0.0, 0.0, 0.0, 1.0], "track": "normal", "map": "none"}).encode()


@pytest.mark.parametrize("datagram", [
    b"[" * 60000,                                          # deep nesting, one UDP datagram: RecursionError in json
    b'{"v": 1, "t": "pose", "seq": ' + b"1" * 5000 + b"}",  # a number of 5000 digits: ValueError in int()
    b'{"v": 1, "pad": "' + b"x" * 10000 + b'"}',            # far larger than a pose
], ids=["deep", "long-number", "large"])
def test_a_hostile_datagram_is_refused_not_raised(datagram):
    t = pp.Tracker()
    t.feed(datagram, 0.0, "10.0.0.66")  # raised before the fix
    assert t.invalid == 1 and t.pose is None
    t.feed(pose(1), 0.1, "10.0.0.2")
    assert t.poses == 1


BIG = 10**400  # under 4096 bytes and under Python's 4300-digit limit, but too large for a float


@pytest.mark.parametrize("key,value", [("ts", BIG), ("wall", BIG), ("front", BIG), ("p", [BIG, 0, 0]), ("q", [BIG, 0, 0, 1])])
def test_a_number_too_large_for_a_float_is_refused_not_raised(key, value):
    d = json.loads(pose(1))
    d[key] = value
    t = pp.Tracker()
    t.feed(json.dumps(d).encode(), 0.0, "10.0.0.66")  # OverflowError before the fix
    assert t.invalid == 1 and t.pose is None


def test_a_hello_with_a_huge_rate_is_refused_not_raised():
    hello = {"v": 1, "t": "hello", "session": SESSION, "device": "d", "app": "a", "rate": BIG, "mount": "portrait"}
    t = pp.Tracker()
    t.feed(json.dumps(hello).encode(), 0.0, "10.0.0.66")
    assert t.invalid == 1


def test_a_huge_seq_cannot_freeze_the_marker():
    t = pp.Tracker()
    t.feed(pose(1), 0.0, "10.0.0.2")
    t.feed(pose(10**18), 0.01, "10.0.0.66")  # before the fix every later pose of the session was "late"
    t.feed(pose(2), 0.03, "10.0.0.2")
    assert t.pose.seq == 2 and t.invalid == 1


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def quiet_listener(**kw) -> tuple[pp.PhonePose, Clock]:
    clock = Clock()
    phone = pp.PhonePose(pp.listen("127.0.0.1:0"), clock=clock, **kw)
    phone.send_acks = lambda *a, **k: None  # no acks to the made-up addresses
    return phone, clock


def test_only_the_named_senders_reach_the_parser():
    """Aikido 1241658539 / 1241658557: --phone-pose-from limits who may send a pose."""
    phone, clock = quiet_listener(allow=pp.senders("100.64.0.0/10, 192.168.1.23"))
    phone.received(pose(1), ("10.0.0.66", 5000))
    assert phone.dropped["sender"] == 1 and phone.tracker.pose is None and phone.tracker.invalid == 0
    phone.received(pose(1), ("100.101.102.103", 5000))  # the phone's Tailscale address
    phone.received(pose(2), ("192.168.1.23", 5001))  # the phone's wifi address
    assert phone.tracker.poses == 2 and phone.snapshot()["only_from"] == ["100.64.0.0/10", "192.168.1.23/32"]
    phone.close()
    assert pp.senders(None) is None and pp.senders("") is None
    with pytest.raises(ValueError, match="--phone-pose-from"):
        pp.senders("the phone")


RECOMMENDED = "100.64.0.0/10,169.254.0.0/16,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"  # docs/position.md: Tailscale, the USB cable, the wifi


def test_the_recommended_list_takes_the_live_phones_three_paths_and_nothing_else():
    allow = pp.senders(RECOMMENDED)
    assert [str(n) for n in allow] == RECOMMENDED.split(",")
    phone, clock = quiet_listener(allow=allow)
    for n, sender in enumerate(["100.101.102.103", "169.254.12.34", "10.1.2.3", "172.20.0.5", "192.168.97.10"]):
        phone.received(pose(n + 1), (sender, 5000))  # Tailscale, the cable (link-local), three kinds of wifi
    assert phone.dropped["sender"] == 0
    for sender in ["8.8.8.8", "172.32.0.1", "100.128.0.1"]:  # the internet, and just outside 172.16/12 and 100.64/10
        phone.received(pose(9), (sender, 5000))
    assert phone.dropped["sender"] == 3
    phone.close()
    reachable = pp.PhonePose(pp.listen("0.0.0.0:0"), allow=allow)  # beyond loopback: the list is what lets it start
    reachable.close()


def test_a_large_datagram_is_dropped_before_the_parser():
    phone, _ = quiet_listener()
    phone.received(b"{" + b" " * pp.MAX_DATAGRAM + b"}", ("10.0.0.66", 5000))
    assert phone.dropped["size"] == 1 and phone.tracker.invalid == 0  # never parsed
    phone.close()


def test_a_flood_is_cut_to_the_rate_limits_and_the_phone_still_gets_through():
    """Aikido 1241658557: per sender and in all, the listener parses a bounded number of datagrams a second."""
    phone, clock = quiet_listener()
    for i in range(1000):  # one second's flood from one address, all at once
        phone.received(b"rubbish", ("10.0.0.66", 5000))
    assert phone.tracker.invalid == pp.SENDER_RATE and phone.dropped["rate"] == 1000 - pp.SENDER_RATE
    for k in range(10):  # many addresses: the total limit holds
        for i in range(100):
            phone.received(b"rubbish", (f"10.0.1.{k}", 5000))
    assert phone.tracker.invalid <= pp.TOTAL_RATE
    clock.t += 1.0  # a second later the budgets are full again
    for seq in range(30):  # the phone: 30 poses a second
        clock.t += 1 / 30
        phone.received(pose(seq), ("192.168.1.23", 5001))
    assert phone.tracker.poses == 30
    assert len(phone._budgets) <= pp.RATE_SENDERS
    phone.close()


def test_a_new_session_from_another_address_cannot_take_over_a_live_one():
    """Aikido 1241658539: a stranger's session must not drop the operator's alignment while the phone sends."""
    t = pp.Tracker()
    t.feed(pose(1), 0.0, "192.168.1.23")
    t.alignment = pp.Alignment(0.1, 1.0, 2.0)
    stranger = str(uuid.uuid4())
    assert t.feed(pose(1, stranger), 0.1, "10.0.0.66") is None
    assert t.session == SESSION and t.alignment is not None and t.refused_sessions == 1
    t.feed(pose(2), 0.2, "100.101.102.103")  # the same session on the phone's second path
    restarted = str(uuid.uuid4())
    assert t.feed(pose(0, restarted), 0.3, "100.101.102.103") is not None  # the app restarted: from an address it used
    assert t.session == restarted and t.alignment is None
    later = str(uuid.uuid4())
    assert t.feed(pose(0, later), 0.3 + pp.STALE_S + 0.1, "10.0.0.9") is not None  # the current session is stale: any address
    assert t.session == later
