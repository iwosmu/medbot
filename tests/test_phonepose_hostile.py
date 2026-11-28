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


def test_a_huge_seq_cannot_freeze_the_marker():
    t = pp.Tracker()
    t.feed(pose(1), 0.0, "10.0.0.2")
    t.feed(pose(10**18), 0.01, "10.0.0.66")  # before the fix every later pose of the session was "late"
    t.feed(pose(2), 0.03, "10.0.0.2")
    assert t.pose.seq == 2 and t.invalid == 1
