"""The walk's phone source against datagrams from anyone on the wifi.

nav has no phone decoder of its own any more: PlacedPhone reads phonepose's Tracker. These are the
datagrams that once raised out of nav's own decoder (7804446); fed to the one parser, they give the
walk no position.
"""

import json
from types import SimpleNamespace

import pytest

from medbot import phonepose
from medbot.nav import phone

SESSION = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"


def walk_source_after(*datagrams):
    tracker = phonepose.Tracker()
    for d in datagrams:
        tracker.feed(d, 0.0, "10.0.0.66")
    tracker.set_alignment(0.0, 0.0, 0.0, None, 0.0) if tracker.pose is not None else None
    return tracker, phone.PlacedPhone(SimpleNamespace(tracker=tracker))


def big(key):
    d = json.loads(phone.encode(7, SESSION, 1.0, (0, 0, 0), (0, 0, 0, 1), front=1.0))
    d[key] = [10**400] * len(d[key]) if isinstance(d[key], list) else 10**400
    return json.dumps(d).encode()


@pytest.mark.parametrize(
    "datagram",
    [b"[" * 60000, b'{"v": 1, "pad": "' + b"x" * 10000 + b'"}', big("ts"), big("front"), big("p"), big("q"),
     phone.encode(10**18, SESSION, 1.0, (0, 0, 0), (0, 0, 0, 1))],
    ids=["deep", "large", "huge-ts", "huge-front", "huge-p", "huge-q", "huge-seq"],
)  # fmt: skip
def test_a_hostile_datagram_gives_the_walk_no_position(datagram):
    tracker, source = walk_source_after(datagram)  # raised out of nav's own decoder before 7804446
    assert tracker.pose is None and tracker.invalid == 1
    assert source.latest() is None and source.why_not == "no pose from the phone yet"


def test_a_good_pose_after_them_is_one():
    tracker, source = walk_source_after(b"[" * 60000, phone.encode(7, SESSION, 1.0, (0, 0, 0), (0, 0, 0, 1)))
    assert tracker.pose.seq == 7 and source.latest() is not None
