"""Who drives, and the dead-man.

One browser tab drives at a time. It sends stick values about ten times a
second while a key is held. Each one goes to the robot at once. When no
command comes for `deadman_s`, the robot gets a stop. A stop also goes out
when the tab closes its socket and when the server shuts down.
"""

from __future__ import annotations

import asyncio
import math
import time

from .lite3 import ACK_DRIVE_S, ACK_FRESH_S, BACK, DRIVE, PROBE, WAIT, Lite3Link


class Moving(Exception):
    """Stand/sit is refused while the robot walks."""


class TooSoon(Exception):
    """Stand/sit is refused while the last one may still be under way."""


class NotWaiting(Exception):
    """An answer is refused when the watchdog on the robot did not ask."""


# Why the robot does not take driving now, by the watchdog's state.
BUSY = {
    BACK: "the robot is walking back",
    WAIT: "the robot waits for your answer",
    PROBE: "the robot is looking for connection",
}
# How long the robot may look for connection, in seconds.
PROBE_S = (1.0, 10.0)

# The robot is up or down within about 6 s. A second toggle before that undoes the first.
POSTURE_PAUSE_S = 8.0


def _stick(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError("not a number")
    return max(-1.0, min(1.0, float(v)))


class Driver:
    def __init__(self, link: Lite3Link, deadman_s: float = 0.3, tick_s: float = 0.05):
        self.link = link
        self.deadman_s = deadman_s
        self.tick_s = tick_s
        self.owner: object | None = None  # the socket that drives
        self.applied: tuple[float, float, float] | None = None  # the sticks now in force
        self.link_ok: bool | None = None  # did the last write leave this host
        self._last_cmd = 0.0
        self._posture_at: float | None = None
        self._task: asyncio.Task | None = None

    @property
    def moving(self) -> bool:
        return self.applied is not None

    def start(self) -> None:
        self._task = asyncio.create_task(self._watch())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
        if self.moving:
            self.stop()
        self.link.close()

    def take(self, who: object) -> bool:
        if self.owner is not None and self.owner is not who:
            return False
        self.owner = who
        return True

    def leave(self, who: object) -> None:
        if self.owner is who:
            self.owner = None
            if self.moving:
                self.stop()

    def command(self, who: object, vx, vy, yaw) -> bool:
        """Sticks from the tab that drives. All zero is a stop."""
        if who is not self.owner:
            return False
        sticks = (_stick(vx), _stick(vy), _stick(yaw))
        if sticks == (0.0, 0.0, 0.0):
            if self.moving:
                self.stop()
            return True
        refused = self._refused()
        if refused:
            if self.moving:
                self.stop()  # it may still reach the robot
            self.link.last_error = refused
            return False
        self.link_ok = self.link.send(*sticks)
        self.applied = sticks if self.link_ok else None
        self._last_cmd = time.monotonic()
        return self.link_ok

    def _refused(self) -> str | None:
        """With the watchdog: why driving is refused now, or None."""
        if not self.link.relay:
            return None
        if not self.link.heard_within(ACK_DRIVE_S):
            return "the watchdog on the robot does not answer"
        return BUSY.get(self.link.robot_state)

    def _must_wait(self) -> None:
        if not (self.link.relay and self.link.heard_within(ACK_FRESH_S) and self.link.robot_state == WAIT):
            raise NotWaiting

    def resume(self) -> bool:
        """The person's answer after a walk back: stay in teleop."""
        self._must_wait()
        self.link_ok = self.link.resume()
        return self.link_ok

    def probe(self, vx, vy, seconds) -> bool:
        """The other answer: look for connection this way (sticks) for this long."""
        sticks = (_stick(vx), _stick(vy))
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not PROBE_S[0] <= seconds <= PROBE_S[1]:
            raise ValueError("seconds out of range")
        if sticks == (0.0, 0.0):
            raise ValueError("no direction")
        self._must_wait()
        self.link_ok = self.link.probe(*sticks, 0.0, seconds)
        return self.link_ok

    def stop(self) -> bool:
        """Always sent, moving or not, by anyone."""
        self.applied = None
        self.link_ok = self.link.stop()
        return self.link_ok

    def stand_sit(self) -> bool:
        if self.moving:
            raise Moving
        now = time.monotonic()
        if self._posture_at is not None and now - self._posture_at < POSTURE_PAUSE_S:
            raise TooSoon
        self.link_ok = self.link.stand_sit()
        if self.link_ok:
            self._posture_at = now
        return self.link_ok

    async def _watch(self) -> None:
        next_ping = 0.0
        while True:
            await asyncio.sleep(self.tick_s)
            now = time.monotonic()
            if self.moving and now - self._last_cmd > self.deadman_s:
                self.stop()
            if self.link.relay:
                self.link.heard  # reads the acks now: an ack counts from when it is read
                if not self.moving and now >= next_ping:
                    next_ping = now + 0.2
                    self.link.ping()  # so the page shows whether the robot side answers
