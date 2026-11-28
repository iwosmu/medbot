"""A fault in an autopilot or in one tick must not keep a stop from going out."""

from __future__ import annotations

import asyncio

from medbot.drive import Driver
from test_drive import FakeCerber, link_to  # noqa: F401  (the same stand-in robot)

import pytest


@pytest.fixture
def cerber():
    c = FakeCerber()
    yield c
    c.sock.close()


def broken_callback(why: str) -> None:
    raise RuntimeError("the autopilot crashed")


ZEROS = [(320, 0.0), (325, 0.0), (321, -0.0)] * 3


@pytest.mark.parametrize("how", ["stop", "leave", "teleop"])
def test_a_crashing_autopilot_cannot_block_a_stop(cerber, how):
    d = Driver(link_to(cerber))
    me = object()
    assert d.take(me)
    token = d.engage(broken_callback)
    assert d.auto_command(token, 1, 0, 0)
    cerber.drain()
    if how == "stop":
        d.stop()  # raised before the fix, and nothing was sent
    elif how == "leave":
        d.leave(me)
    else:
        d.command(me, 0, 0, 0)
    assert cerber.drain() == ZEROS
    assert not d.moving and not d.auto


async def test_the_deadman_outlives_a_crashing_autopilot(cerber):
    d = Driver(link_to(cerber), deadman_s=0.1, tick_s=0.02)
    d.start()
    token = d.engage(broken_callback)
    d.auto_command(token, 1, 0, 0)
    await asyncio.sleep(0.3)
    assert cerber.drain()[3:] == ZEROS, "the dead-man stopped the autopilot's walk"
    me = object()  # and it still watches: a later teleop walk is stopped too
    d.take(me)
    d.command(me, 1, 0, 0)
    await asyncio.sleep(0.3)
    assert not d.moving
    assert d._task is not None and not d._task.done()
    await d.close()
