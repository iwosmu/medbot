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

from .events import Events
from .lite3 import ACK_DRIVE_S, ACK_FRESH_S, BACK, DRIVE, HOLD, LISTEN, PROBE, WAIT, Lite3Link

log = logging.getLogger("medbot.drive")


class Moving(Exception):
    """Stand/sit is refused while the robot walks."""


class TooSoon(Exception):
    """Stand/sit is refused while the last one may still be under way."""


class NotWaiting(Exception):
    """An answer is refused when the watchdog on the robot did not ask."""


class Busy(Exception):
    """Stand/sit is refused while the watchdog walks the robot, waits for an answer, or is not heard."""


# Why the robot does not take driving now, by the watchdog's state.
BUSY = {
    BACK: "the robot is walking back",
    WAIT: "the robot waits for your answer",
    PROBE: "the robot is looking for connection",
    LISTEN: "the robot listens for the link between two legs of its walk back",
    HOLD: "the robot stays with the person: the phone runs an interview",
}
# The watchdog's states, as they are written to the events and sent to the page.
STATES = ("drive", "back", "wait", "probe", "listen", "hold")
# The states in which the watchdog walks the robot by itself, or will again (a listen ends in a leg;
# a hold ends in WAIT now, and in the rest of the walk back on watchdogs from before 2026-11-29).
OWN_WALK = (BACK, PROBE, LISTEN, HOLD)
# The fastest "look for connection", in m/s. In simulation a look comes back up to this speed
# (scripts/walk-back-sweep.py); faster ones did not. The Speed slider goes to twice that.
PROBE_MPS = 0.3
# How long the robot may look for connection, in seconds.
PROBE_S = (1.0, 10.0)
# Pings to the watchdog while the robot stands: so the page shows whether it answers.
UNHEARD = "the watchdog on the robot does not answer"  # Driver._refused: no ack for ACK_DRIVE_S
PING_S = 0.2
# While the watchdog does not answer, or answers that it walks the robot by itself, faster: it
# takes the link as back after 3 datagrams within 1 s, and the walk back starts --pause-ms after
# its stop (4 s by default; it was 2 s). At 0.2 s the third ping came up to 0.6 s after the link returned, and a 2 s hiccup
# sometimes made the robot walk back (seen end to end).
PING_SILENT_S = 0.05

# The robot is up or down within about 6 s. A second toggle before that undoes the first.
POSTURE_PAUSE_S = 8.0
# A stop that did not leave this host in full is sent again this often, until one does.
STOP_RETRY_S = 0.1
# On shutdown, a stop that fails is tried this many times.
CLOSE_STOP_TRIES = 3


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
    def __init__(self, link: Lite3Link, deadman_s: float = 0.3, tick_s: float = 0.05, events: Events | None = None):
        self.link = link
        self.events = events or Events()
        self._was_heard = False  # for the events: a normal start writes one link-heard and nothing else
        self._was_state = (DRIVE, 0)
        self.deadman_s = deadman_s
        self.tick_s = tick_s
        self.owner: object | None = None  # the socket that drives
        self.applied: tuple[float, float, float] | None = None  # the sticks now in force
        # A write that moved the robot, or a stop, failed: the robot may walk with sticks we no longer know.
        # Until a stop leaves this host in full, `moving` stays True, stand/sit and autopilots are refused,
        # and the watch sends the stop again every STOP_RETRY_S.
        self.stop_due = False
        self._stop_retry_at = 0.0
        self.link_ok: bool | None = None  # did the last write leave this host
        self._last_cmd = 0.0
        self._probe_grant = None
        self._posture_at: float | None = None
        self._task: asyncio.Task | None = None
        self.on_deadman = None
        self.on_relay_change = None
        self.on_auto_event = None
        self._auto: tuple[object, object] | None = None  # (token, on_cancel) of the autopilot that drives
        self._auto_holds = False  # that autopilot holds while the watchdog does not answer (engage)
        self._cancelled = False  # an autopilot was cancelled and on_auto_event has not heard yet
        self.stops = 0  # how many stops went out: a real search (search/real.py) sees one that came between two legs
        # --teleop-guard (nav.watch.AheadWatch.teleop_filter): (vx, vy, yaw, full stick) -> sticks. None: teleop as it is.
        self.teleop_filter = None

    @property
    def auto(self) -> bool:
        """An autopilot (nav.follower) drives now."""
        return self._auto is not None

    def engage(self, on_cancel, *, hold_unheard: bool = False) -> object | None:
        """An autopilot asks to drive. It gets a token, or None while the robot moves or another one drives.

        The autopilot is never the owner: the tab keeps its socket, and
        anything teleop does ends the autopilot at once. `on_cancel(why)`
        is called then, and the token is dead for good.

        `hold_unheard` (a real walk with --walk-hold-s): a watchdog that does not answer does not end the autopilot.
        Its commands go out as zeros instead, and the autopilot holds (nav/follower.py) until the acks are back
        or its own limit ends it. The robot stands either way: the watchdog stops it after 0.5 s with nothing
        heard, and the dead-man after 0.3 s without a command.
        """
        if self.moving or self._auto is not None:
            return None
        token = object()
        self._auto = (token, on_cancel)
        self._auto_holds = hold_unheard
        _notify(self.on_auto_event, "navigation_engaged")
        return token

    def auto_command(self, token: object, vx, vy, yaw) -> bool:
        """Sticks from the autopilot. Nothing is sent for a dead token."""
        if self._auto is None or self._auto[0] is not token:
            return False
        refused = self._refused()
        if refused == UNHEARD and self._auto_holds:  # stand, keep the token: the autopilot holds (engage)
            was = self.moving
            self.link_ok = self.link.send(0.0, 0.0, 0.0)
            self.applied = None  # not moving: the watch pings, so the acks are seen as soon as they come back
            self._after_write(self.link_ok, was)
            self._last_cmd = time.monotonic()
            self.link.last_error = refused
            return self.link_ok
        if refused:  # the autopilot must not drive into silence, or while the robot walks back
            # Ended for good: after a walk back and the person's answer it must not walk on by itself.
            self._cancel_auto(refused)
            if self.moving:
                self._halt()  # it may still reach the robot
            self.link.last_error = refused
            self._tell_cancelled()
            return False
        sticks = (_stick(vx), _stick(vy), _stick(yaw))
        was = self.moving
        self.link_ok = self.link.send(*sticks)
        self.applied = sticks if self.link_ok else None
        self._after_write(self.link_ok, was)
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
        self._halt()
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
        self._cancelled = True  # told by _tell_cancelled, after the stop or the command that ended it went out
        return True

    def _tell_cancelled(self) -> None:
        if self._cancelled:
            self._cancelled = False
            _notify(self.on_auto_event, "navigation_cancelled")

    @property
    def moving(self) -> bool:
        """Sticks are in force, or a stop has not left this host in full: the robot may walk."""
        return self.applied is not None or self.stop_due

    def _after_write(self, ok: bool, was_moving: bool) -> None:
        """After a write that moves the robot. A failed one is a stop that is due when the robot was
        walking, or when some of its datagrams left this host (UDP cannot tell what arrived)."""
        if ok:
            self.stop_due = False
        elif was_moving or getattr(self.link, "last_sent", 1):
            self._stop_failed()

    def _stop_failed(self) -> None:
        if not self.stop_due:
            log.warning("the stop did not leave this host in full (%s): sending it again every %.0f ms",
                        self.link.last_error, STOP_RETRY_S * 1000)
        self.stop_due = True
        self._stop_retry_at = time.monotonic() + STOP_RETRY_S

    def _halt(self) -> bool:
        """The stop's datagrams. A failed one keeps `moving` True when the robot may walk."""
        was = self.moving
        self.applied = None
        self.link_ok = self.link.stop()
        if self.link_ok:
            if self.stop_due:
                log.warning("the stop went out at last")
            self.stop_due = False
        elif was:
            self._stop_failed()
        return self.link_ok

    def start(self) -> None:
        self._task = asyncio.create_task(self._watch())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._cancel_auto("medbot shuts down")
        if self.moving or self._probe_grant or self._robot_walks_by_itself():
            for attempt in range(CLOSE_STOP_TRIES):
                if self.stop() or not self.stop_due:
                    break
                await asyncio.sleep(STOP_RETRY_S)
        self._tell_cancelled()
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
            if self.moving or self._robot_walks_by_itself():
                self.stop()
            self._tell_cancelled()

    def command(self, who: object, vx, vy, yaw) -> bool:
        """Sticks from the tab that drives. All zero is a stop."""
        if who is not self.owner:
            return False
        try:
            return self._command(vx, vy, yaw)
        finally:
            self._tell_cancelled()  # teleop took over: told after its command or stop went out

    def _command(self, vx, vy, yaw) -> bool:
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
        refused = self._refused()
        if refused:
            if self.moving:
                self.stop()  # it may still reach the robot
            self.link.last_error = refused
            return False
        if self.teleop_filter is not None:
            sticks = tuple(_stick(v) for v in self.teleop_filter(*sticks, self.link.full_stick))
        was = self.moving
        self.link_ok = self.link.send(*sticks)
        self.applied = sticks if self.link_ok else None
        self._after_write(self.link_ok, was)
        self._last_cmd = time.monotonic()
        return self.link_ok

    def _refused(self) -> str | None:
        """With the watchdog: why driving is refused now, or None."""
        if not self.link.relay:
            return None
        if not self.link.heard_within(ACK_DRIVE_S):
            return UNHEARD
        state = self.link.robot_state
        if state == DRIVE:
            return None
        return BUSY.get(state, f"the watchdog reports a state medbot does not know ({state})")  # refused all the same

    def unheard(self) -> bool:
        """With the watchdog: no ack for ACK_DRIVE_S (0.5 s). For an autopilot that holds (engage)."""
        return bool(self.link.relay) and not self.link.heard_within(ACK_DRIVE_S)

    def _robot_walks_by_itself(self) -> bool:
        """With the watchdog: it walks the robot back or looks for connection. Our own `moving` is False then."""
        if not self.link.relay:
            return False
        self.link.heard  # reads the acks that came, so the state is the newest one
        return self.link.robot_state in OWN_WALK  # also a stale one: a stop into silence costs nothing

    def _must_wait(self, states=(WAIT,)) -> None:
        if not (self.link.relay and self.link.heard_within(ACK_FRESH_S) and self.link.robot_state in states):
            raise NotWaiting

    def resume(self) -> bool:
        """The person's answer after a walk back: stay in teleop. Also in a hold (--phone-link): the
        person drives again, and the robot no longer waits for the phone's interview."""
        self._must_wait((WAIT, HOLD))
        self.link_ok = self.link.resume()
        if self.link_ok:
            self._probe_grant = None
        return self.link_ok

    def probe(self, vx, vy, seconds, *, verified=None) -> bool:
        """The other answer: look for connection this way (sticks) for this long."""
        sticks = (_stick(vx), _stick(vy))
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not PROBE_S[0] <= seconds <= PROBE_S[1]:
            raise ValueError("seconds out of range")
        if sticks == (0.0, 0.0):
            raise ValueError("no direction")
        self._must_wait()
        full = self.link.full_stick
        vx, vy = (max(-PROBE_MPS / top, min(PROBE_MPS / top, stick)) if top > PROBE_MPS else stick for stick, top in zip(sticks, (full.vx, full.vy)))
        self.link_ok = self.link.probe(vx, vy, 0.0, seconds)
        if self.link_ok and verified is not None:
            self._probe_grant = (time.monotonic() + seconds, verified)
        return self.link_ok

    def stop(self) -> bool:
        """Always sent, moving or not, by anyone."""
        self.stops += 1
        self._probe_grant = None
        self._cancel_auto("stop")
        self._halt()
        self._tell_cancelled()
        return self.link_ok

    def stand_sit(self) -> bool:
        if self.moving:  # also while a stop is due: the robot may still walk
            raise Moving
        refused = self._refused()  # our own `moving` does not see a robot the watchdog walks
        if refused:
            raise Busy(refused)
        now = time.monotonic()
        if self._posture_at is not None and now - self._posture_at < POSTURE_PAUSE_S:
            raise TooSoon
        self.link_ok = self.link.stand_sit()
        if self.link_ok:
            self._posture_at = now
        return self.link_ok

    def _note_the_link(self, heard: bool) -> None:
        """Write an event when the watchdog starts or stops answering, or does something else."""
        if heard != self._was_heard:
            self._was_heard = heard
            self.events.write("link-heard" if heard else "link-silent")
        state, leg = self.link.robot_state, self.link.robot_leg
        if heard and (state, leg) != self._was_state and state is not None and state < len(STATES):
            self._was_state = (state, leg)
            if state in (BACK, LISTEN, HOLD):
                self.events.write("robot-state", state=STATES[state], leg=leg)  # leg 0: the pause before the first leg
            else:
                self.events.write("robot-state", state=STATES[state])

    async def _watch(self) -> None:
        next_ping = 0.0
        relay_state = None
        while True:
            await asyncio.sleep(self.tick_s)
            try:
                now = time.monotonic()
                if self._probe_grant:
                    end, verified = self._probe_grant
                    if now >= end:
                        self._probe_grant = None
                    elif not verified():
                        self.stop()
                if self.applied is not None and now - self._last_cmd > self.deadman_s:
                    self._cancel_auto("the dead-man: no command in time")
                    self.stop()
                    _notify(self.on_deadman)  # after the stop went out; an observer that throws is logged
                elif self.stop_due and now >= self._stop_retry_at:
                    # The same stop again, until it leaves this host in full. Not a new stop: `stops` counts
                    # it once, and the autopilot was cancelled when it first went out.
                    self._halt()
                if self.link.relay:
                    self._note_the_link(self.link.heard)  # reads the acks now: an ack counts from when it is read
                    if not self.moving and now >= next_ping:
                        settled = self.link.heard_within(ACK_DRIVE_S) and self.link.robot_state not in OWN_WALK
                        next_ping = now + (PING_S if settled else PING_SILENT_S)
                        self.link.ping()  # so the page shows whether the robot side answers
                    if self.on_relay_change is not None:  # telemetry only: changes no ping, stop or command
                        heard = self.link.heard
                        if heard != relay_state:
                            relay_state = heard
                            _notify(self.on_relay_change, "relay_heard" if heard else "relay_stale")
            except Exception:  # one bad tick must not end the dead-man for the rest of the run
                log.exception("dead-man tick failed; it keeps watching")
