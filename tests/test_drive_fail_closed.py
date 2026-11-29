"""A write or a stop that fails must not count as a robot that stands (Aikido 1241658555).

UDP cannot tell what arrived. When the stop, or a write that moves the robot, does not leave this host
in full, the driver keeps `moving` True, refuses stand/sit and autopilots, and sends the stop again until
one leaves in full.
"""

from __future__ import annotations

import asyncio

import pytest

from medbot.drive import Driver, Moving
from medbot.lite3 import FullStick, Lite3Link, command


class FlakyLink(Lite3Link):
    """Every datagram is recorded. While `down`, a write fails after `leaks` of its datagrams left."""

    def __init__(self):
        super().__init__("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
        self.sent: list[bytes] = []
        self.down = False
        self.leaks = 0
        self.stops_tried = 0

    def stop(self) -> bool:
        self.stops_tried += 1
        return super().stop()

    def _write(self, datagrams):
        if self.down:
            self.sent += datagrams[: self.leaks]
            self.last_sent = min(self.leaks, len(datagrams))
            self.last_error = "no route to the robot"
            return False
        self.sent += datagrams
        self.last_sent = len(datagrams)
        return True


STOP = command(0.0, 0.0, 0.0) * 3


def walking(link: FlakyLink) -> tuple[Driver, object]:
    d = Driver(link, deadman_s=0.15, tick_s=0.02)
    me = object()
    assert d.take(me)
    assert d.command(me, 1, 0, 0)
    return d, me


def test_a_failed_stop_keeps_the_robot_moving():
    link = FlakyLink()
    d, _ = walking(link)
    link.down = True
    assert d.stop() is False
    assert d.moving and d.stop_due
    with pytest.raises(Moving):
        d.stand_sit()
    assert d.engage(lambda why: None) is None, "no autopilot while a stop is due"


def test_a_failed_command_while_walking_keeps_the_robot_moving():
    link = FlakyLink()
    d, me = walking(link)
    link.down = True
    assert d.command(me, 0.5, 0, 0) is False
    assert d.applied is None and d.moving
    with pytest.raises(Moving):
        d.stand_sit()


def test_a_partial_command_from_standing_is_a_stop_due():
    link = FlakyLink()
    d = Driver(link)
    me = object()
    d.take(me)
    link.down, link.leaks = True, 1  # the forward velocity left, the rest did not
    assert d.command(me, 1, 0, 0) is False
    assert d.moving and d.stop_due


def test_a_command_that_sent_nothing_from_standing_changes_nothing():
    link = FlakyLink()
    d = Driver(link)
    me = object()
    d.take(me)
    link.down = True
    assert d.command(me, 1, 0, 0) is False
    assert not d.moving and not d.stop_due


def test_a_stop_that_goes_out_clears_it():
    link = FlakyLink()
    d, _ = walking(link)
    link.down = True
    d.stop()
    link.down = False
    assert d.stop() is True
    assert not d.moving and not d.stop_due


async def test_the_watch_sends_the_stop_again_until_it_goes_out():
    link = FlakyLink()
    d, _ = walking(link)
    told = []
    d.on_deadman = lambda: told.append(1)
    d.start()
    link.down = True
    await asyncio.sleep(0.6)  # the dead-man's stop fails, and each retry too
    assert d.moving and link.stops_tried >= 3
    assert told == [1], "the dead-man fired once; the rest are retries"
    assert d.stops == 1, "a retry is the same stop, counted once"
    link.sent.clear()
    link.down = False
    await asyncio.sleep(0.2)
    assert link.sent[: len(STOP)] == STOP
    assert not d.moving and not d.stop_due
    tried = link.stops_tried
    await asyncio.sleep(0.2)
    assert link.stops_tried == tried, "no more stops once one went out"
    await d.close()


async def test_a_failed_autopilot_write_and_release_keep_the_stop_due():
    link = FlakyLink()
    d = Driver(link)
    token = d.engage(lambda why: None)
    assert d.auto_command(token, 1, 0, 0)
    link.down = True
    assert d.auto_command(token, 0.5, 0, 0) is False
    assert d.moving and d.stop_due
    assert d.release(token) is False
    assert d.moving and d.stop_due


async def test_close_tries_the_stop_more_than_once():
    link = FlakyLink()
    d, _ = walking(link)
    link.down = True
    await d.close()
    assert link.stops_tried >= 3
