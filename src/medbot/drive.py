"""Who drives, and the dead-man.

One browser tab drives at a time. It sends stick values about ten times a
second while a key is held. Each one goes to the robot at once. When no
command comes for `deadman_s`, the robot gets a stop. A stop also goes out
when the tab closes its socket and when the server shuts down.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time

from .lite3 import Lite3Link

log = logging.getLogger("medbot.drive")


class Moving(Exception):
    """Stand/sit is refused while the robot walks."""


class TooSoon(Exception):
    """Stand/sit is refused while the last one may still be under way."""


# The robot is up or down within about 6 s. A second toggle before that undoes the first.
POSTURE_PAUSE_S = 8.0


def _stick(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("not a number")
    try:
        f = float(v)
    except OverflowError:  # an int of hundreds of digits
        raise ValueError("not a number") from None
    if not math.isfinite(f):
        raise ValueError("not a number")
    return max(-1.0, min(1.0, f))


def _notify(observer, *args, **kwargs) -> None:
    if observer is not None:
        try:
            observer(*args, **kwargs)
        except Exception:
            log.exception("drive telemetry observer failed")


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
        self.on_deadman = None
        self.on_relay_change = None
        self.on_auto_event = None
        self._auto: tuple[object, object] | None = None  # (token, on_cancel) of the autopilot that drives

    @property
    def auto(self) -> bool:
        """An autopilot (nav.follower) drives now."""
        return self._auto is not None

    def engage(self, on_cancel) -> object | None:
        """An autopilot asks to drive. It gets a token, or None while the robot moves or another one drives.

        The autopilot is never the owner: the tab keeps its socket, and
        anything teleop does ends the autopilot at once. `on_cancel(why)`
        is called then, and the token is dead for good.
        """
        if self.moving or self._auto is not None:
            return None
        token = object()
        self._auto = (token, on_cancel)
        _notify(self.on_auto_event, "navigation_engaged")
        return token

    def auto_command(self, token: object, vx, vy, yaw) -> bool:
        """Sticks from the autopilot. Nothing is sent for a dead token."""
        if self._auto is None or self._auto[0] is not token:
            return False
        sticks = (_stick(vx), _stick(vy), _stick(yaw))
        self.link_ok = self.link.send(*sticks)
        self.applied = sticks if self.link_ok else None
        self._last_cmd = time.monotonic()  # so the dead-man covers the autopilot too
        if self.link_ok:
            _notify(self.on_auto_event, "navigation_commanded", vx=sticks[0], vy=sticks[1], yaw=sticks[2])
        else:
            _notify(self.on_auto_event, "navigation_write_failed")
        return self.link_ok

    def release(self, token: object) -> bool:
        """The autopilot is done: the normal stop goes out. Nothing happens for a dead token."""
        if self._auto is None or self._auto[0] is not token:
            return False
        self._auto = None
        self.applied = None
        self.link_ok = self.link.stop()
        _notify(self.on_auto_event, "navigation_released")
        return self.link_ok

    def _cancel_auto(self, why: str) -> bool:
        """Teleop wins. True when an autopilot was driving."""
        if self._auto is None:
            return False
        _, on_cancel = self._auto
        self._auto = None
        try:
            on_cancel(why)
        except Exception:  # the autopilot's own trouble must never keep the stop from going out
            log.exception("the autopilot's cancel callback failed (%s); the stop goes out anyway", why)
        _notify(self.on_auto_event, "navigation_cancelled")
        return True

    @property
    def moving(self) -> bool:
        return self.applied is not None

    def start(self) -> None:
        self._task = asyncio.create_task(self._watch())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._cancel_auto("medbot shuts down")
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
            self._cancel_auto("the driving tab closed")
            if self.moving:
                self.stop()

    def command(self, who: object, vx, vy, yaw) -> bool:
        """Sticks from the tab that drives. All zero is a stop."""
        if who is not self.owner:
            return False
        try:
            sticks = (_stick(vx), _stick(vy), _stick(yaw))
        except ValueError:
            if self._cancel_auto("a command from the driving tab"):
                self.stop()  # a broken command still takes over: the autopilot's speed must not stay in force
            raise
        was_auto = self._cancel_auto("a command from the driving tab")
        if sticks == (0.0, 0.0, 0.0):
            if self.moving or was_auto:
                self.stop()
            return True
        self.link_ok = self.link.send(*sticks)
        self.applied = sticks if self.link_ok else None
        self._last_cmd = time.monotonic()
        return self.link_ok

    def stop(self) -> bool:
        """Always sent, moving or not, by anyone."""
        self._cancel_auto("stop")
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
        relay_state = None
        while True:
            await asyncio.sleep(self.tick_s)
            try:
                now = time.monotonic()
                if self.moving and now - self._last_cmd > self.deadman_s:
                    self._cancel_auto("the dead-man: no command in time")
                    self.stop()
                    _notify(self.on_deadman)
                if self.link.relay and now >= next_ping:
                    next_ping = now + 0.5
                    if not self.moving:
                        self.link.ping()  # so the page shows whether the robot side answers
                    if self.on_relay_change is not None:
                        heard = self.link.heard
                        if heard != relay_state:
                            _notify(self.on_relay_change, "relay_heard" if heard else "relay_stale")
                            relay_state = heard
            except Exception:  # one bad tick must not end the dead-man for the rest of the run
                log.exception("dead-man tick failed; it keeps watching")
