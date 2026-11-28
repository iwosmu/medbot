#!/usr/bin/env python3
"""medbot's watchdog, for the computer on top of Cerber.

It is a relay. medbot sends its commands here, not to the motion controller.
The watchdog checks each one and passes it on. When the robot walks and
no velocity comes from medbot for --timeout-ms, the watchdog stops the robot
itself: three zero velocities, then the manual-mode frame. So a lost wifi
link, a crashed laptop or a killed medbot cannot leave the robot walking.

  * Only known commands pass: the three velocities, the heartbeat, auto and
    manual mode, and stand/sit. Everything else is dropped.
  * Velocities are clamped to --max-vx/--max-vy/--max-yaw. NaN and inf are dropped.
  * Each datagram from medbot gets a short ack back, so medbot can show
    whether the robot side really hears it (UDP alone cannot tell).
  * One client at a time. Another sender is ignored until the first one
    has been silent for --client-hold-s.
  * The watchdog never sends stand/sit by itself: it is a toggle, and the
    watchdog cannot see the posture. It only passes on the operator's.

Standard library only, and Python 3.6 syntax, so it runs on the robot's
own Python. Run it on the robot:

    python3 medbot_watchdog.py --controller 192.168.1.120:43893

The command format is described in medbot's src/medbot/lite3.py.
"""

import argparse
import collections
import math
import select
import signal
import socket
import struct
import sys
import time

VX, VY, YAW = 320, 325, 321
VELOCITY = struct.Struct("<iiid")
SIMPLE = struct.Struct("<III")
STAND_SIT = 0x21010202
AUTO_MODE = 0x21010C03
MANUAL_MODE = 0x21010C02
HEARTBEAT = 0x21040001
PASS_SIMPLE = (HEARTBEAT, AUTO_MODE, MANUAL_MODE, STAND_SIT)
ZERO_REPEATS = 3

# The record of movement: one sample of the three velocities every this long.
RECORD_STEP_S = 0.1
# The client counts as heard, for starting a new record, when its last datagram is this recent.
HEARD_S = 1.0
# The fastest the watchdog walks the robot by itself (walk back, look for connection), in m/s,
# forward and sideways, whatever the client asked: medbot's own cap for a look (PROBE_MPS).
# A live client's commands keep the --max-vx/--max-vy limits.
OWN_MPS = 0.3

# What the watchdog is doing. medbot reads it from every ack.
#   DRIVE  passes medbot's commands on
#   BACK   the link is lost: waits, then walks back the way the robot came
#   WAIT   walked back: drops all driving until the person answers
#   PROBE  looks for connection in a direction the person chose
DRIVE, BACK, WAIT, PROBE = 0, 1, 2, 3

# medbot -> watchdog: "are you there", answered but not passed on.
PING = b"MBWDping"
# medbot -> watchdog: the person's answer "stay in teleop".
RESUME = b"MBWDresu"
# medbot -> watchdog: the answer "look for connection": magic, vx, vy, yaw (wire sign), seconds.
PROBE_CMD = struct.Struct("<8sdddd")
PROBE_MAGIC = b"MBWDprob"
# watchdog -> medbot: magic, version, moving flag, state, datagram counter.
ACK = struct.Struct("<4sBBHI")
ACK_MAGIC = b"MBWD"


def stop_frames():
    """The stop medbot also sends: three zero velocities, then manual mode."""
    zero = [VELOCITY.pack(VX, 8, 1, 0.0), VELOCITY.pack(VY, 8, 1, 0.0), VELOCITY.pack(YAW, 8, 1, -0.0)]
    return zero * ZERO_REPEATS + [SIMPLE.pack(MANUAL_MODE, 0, 0)]


def drive_frames(beat, vx, vy, yaw):
    """One velocity as medbot sends it: heartbeat, auto mode, the three axes. yaw in its wire sign."""
    return [SIMPLE.pack(HEARTBEAT, beat & 0xFFFFFFFF, 0), SIMPLE.pack(AUTO_MODE, 0, 0),
            VELOCITY.pack(VX, 8, 1, vx), VELOCITY.pack(VY, 8, 1, vy), VELOCITY.pack(YAW, 8, 1, yaw)]


def on_grid(last, now):
    """The time of this step: one RECORD_STEP_S after the last one, so a late tick does not
    stretch every step that follows (the select loop ticks every 20 ms or later). A first step,
    or one after a gap, starts the grid again from now."""
    if last is None or now - last >= 2 * RECORD_STEP_S:
        return now
    return last + RECORD_STEP_S


def own_pace(vx, vy, yaw):
    """How many steps of RECORD_STEP_S one step at (vx, vy, yaw) needs so that no step is over
    OWN_MPS: the same distance and the same turn, slower and longer."""
    fastest = max(abs(vx), abs(vy))
    return max(1, int(math.ceil(fastest / OWN_MPS - 1e-9)))


def host_port(text):
    host, _, port = text.rpartition(":")
    return host, int(port)


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, file=sys.stderr, flush=True)


class Watchdog:
    def __init__(self, listen, controller, timeout_s=0.5, limits=(0.6, 0.3, 1.0), client_hold_s=2.0, clock=time.monotonic,
                 sock=None, walk_back=False, record_s=10.0, pause_s=2.0, link_back=(3, 1.0), probe_max_s=10.0, rest_s=5.0):
        self.controller = controller
        self.timeout_s = timeout_s
        self.limits = {VX: limits[0], VY: limits[1], YAW: limits[2]}
        self.client_hold_s = client_hold_s
        self.clock = clock
        self.walk_back = walk_back
        self.pause_s = pause_s
        self.link_back = link_back
        self.probe_max_s = probe_max_s
        self.rest_s = rest_s
        self.stood_at = None  # since when the robot stands, in DRIVE
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(listen)
        self.sock = sock  # given: a test's or a simulation's stand-in
        self.address = self.sock.getsockname()
        # The last record_s of movement, oldest first: (vx, vy, yaw) as passed on.
        self.record = collections.deque(maxlen=int(round(record_s / RECORD_STEP_S)))
        self.sampled_at = None
        self.state = DRIVE
        self.beat = 0  # the last heartbeat passed on; the watchdog's own continue from it
        self.lost_at = None  # when the stop for a lost link went out
        self.stepped_at = None  # the watchdog's own last velocity
        self.arrivals = collections.deque()  # when the client was heard since the link was lost
        self.probe = None  # looking for connection: the (vx, vy, yaw) to walk with
        self.probe_until = None
        self.probe_lost = False  # the link went silent during this look
        self.backlog = collections.deque()  # the walk back's next steps, each one at OWN_MPS or slower
        self.client = None
        self.heard_at = None  # last datagram from the client: holds its place as the one client
        self.velocity_at = None  # last velocity passed on: the silence timeout counts from this, so pings cannot hold a walk
        self.axes = {VX: 0.0, VY: 0.0, YAW: 0.0}  # the velocities last passed on
        self.count = 0
        self.stops = 0  # stops the watchdog sent by itself
        self.dropped = 0

    @property
    def moving(self):
        return any(v != 0.0 for v in self.axes.values())

    def close(self):
        self.sock.close()

    def _send(self, frames):
        for frame in frames:
            try:
                self.sock.sendto(frame, self.controller)
            except OSError as e:
                log("cannot reach the controller:", e)
                return False
        return True

    def stop(self, why):
        log("STOP:", why)
        self.axes = {VX: 0.0, VY: 0.0, YAW: 0.0}
        self.stops += 1
        return self._send(stop_frames())

    def _drive(self, vx, vy, yaw):
        """A velocity of the watchdog's own."""
        self.beat += 1
        self.axes = {VX: vx, VY: vy, YAW: yaw}
        self.stepped_at = on_grid(self.stepped_at, self.clock())
        return self._send(drive_frames(self.beat, vx, vy, yaw))

    def _link_is_back(self, now):
        """The client was heard often enough, lately enough. One datagram is not a link."""
        count, window = self.link_back
        self.arrivals.append(now)
        while now - self.arrivals[0] > window:
            self.arrivals.popleft()
        return len(self.arrivals) >= count

    def check(self, data):
        """The datagram to pass on, or None to drop it."""
        if len(data) == VELOCITY.size:
            code, size, kind, value = VELOCITY.unpack(data)
            if code not in self.limits or size != 8 or kind != 1 or not math.isfinite(value):
                return None
            limit = self.limits[code]
            value = max(-limit, min(limit, value))
            self.axes[code] = value
            self.velocity_at = self.clock()
            return VELOCITY.pack(code, 8, 1, value)
        if len(data) == SIMPLE.size:
            code, _, kind = SIMPLE.unpack(data)
            if code == STAND_SIT and self.moving:
                return None  # medbot refuses it while walking too; a toggle mid-walk could drop the robot
            if code in PASS_SIMPLE and kind == 0:
                if code == HEARTBEAT:
                    self.beat = SIMPLE.unpack(data)[1]
                return data
        return None

    def on_datagram(self, data, sender):
        now = self.clock()
        if self.client is not None and sender != self.client:
            if self.heard_at is not None and now - self.heard_at < self.client_hold_s:
                self.dropped += 1
                return  # another client drives
            log("new client", sender)
        elif self.client is None:
            log("client", sender)
        self.client = sender
        self.heard_at = now
        self.count += 1
        if self.state == BACK and self._link_is_back(now):
            if now - self.lost_at < self.pause_s:
                log("the link is back before the walk back: driving goes on")
                self.state = DRIVE
            else:
                self.stop("the link is back")
                self.state = WAIT
        took_over = False
        if self.state == PROBE:
            if len(data) in (VELOCITY.size, SIMPLE.size):
                self.stop("the person takes over")
                self.state = DRIVE
                took_over = True
            elif self.probe_lost and self._link_is_back(now):
                self.stop("found the link")
                self.state = DRIVE
        if data == PING:
            pass
        elif took_over and len(data) == SIMPLE.size and SIMPLE.unpack(data)[0] == STAND_SIT:
            self.dropped += 1  # it ended the look, but a toggle right after a walk could drop the robot
        elif self.state == DRIVE:
            frame = self.check(data)
            if frame is None:
                self.dropped += 1
            else:
                self._send([frame])
        elif self.state == WAIT and data == RESUME:
            log("the person stays in teleop")
            self.state = DRIVE
        elif self.state == WAIT and self._start_probe(data, now):
            pass
        else:
            self.dropped += 1  # nothing drives the robot until the person answers
        try:
            self.sock.sendto(ACK.pack(ACK_MAGIC, 1, int(self.moving), self.state, self.count & 0xFFFFFFFF), sender)
        except OSError:
            pass  # the client is gone; the timeout handles it

    def tick(self):
        now = self.clock()
        if self.state == DRIVE:
            if self.moving and self.velocity_at is not None and now - self.velocity_at > self.timeout_s:
                self.stop("no velocity from %s for %.0f ms while walking" % (self.client, (now - self.velocity_at) * 1000))
                if self.walk_back and self.record:
                    self._lose_the_link(now)
            self._sample(now)
        elif self.state == BACK:
            self._walk_back(now)
        elif self.state == PROBE:
            self._look(now)

    def _start_probe(self, data, now):
        """The answer "look for connection". False: not one, or a broken one."""
        if not self.walk_back or len(data) != PROBE_CMD.size:
            return False
        magic, vx, vy, yaw, seconds = PROBE_CMD.unpack(data)
        if magic != PROBE_MAGIC or not all(math.isfinite(v) for v in (vx, vy, yaw, seconds)) or seconds <= 0:
            return False
        speeds = tuple(max(-self.limits[c], min(self.limits[c], v)) for c, v in ((VX, vx), (VY, vy), (YAW, yaw)))
        if not any(speeds):
            return False
        fastest = max(abs(speeds[0]), abs(speeds[1]))
        if fastest > OWN_MPS:  # the whole velocity scaled down, so the look keeps its direction and curve
            speeds = tuple(v * OWN_MPS / fastest for v in speeds)
        seconds = min(seconds, self.probe_max_s)
        log("looking for connection for %.1f s at" % seconds, speeds)
        self.state = PROBE
        self.probe = speeds
        self.probe_until = now + seconds
        self.probe_lost = False
        self.stepped_at = None
        return True

    def _look(self, now):
        if not self.probe_lost and now - self.heard_at > self.timeout_s:
            self.probe_lost = True
            self.arrivals.clear()
        if now >= self.probe_until - 1e-6:
            if self.probe_lost:
                # Back along the look and, if the link is still not there, on along the older
                # record: a robot walks less far backwards than forwards (seen in simulation).
                self.stop("no link where the robot looked: walking back")
                self._lose_the_link(now)
            else:
                self.stop("the time to look is up, the link never went")
                self.state = DRIVE
        elif self.stepped_at is None or now - self.stepped_at >= RECORD_STEP_S - 1e-6:
            self._drive(*self.probe)
            self.record.append(self.probe)

    def _lose_the_link(self, now):
        self.state = BACK
        self.lost_at = now
        self.stepped_at = None
        self.arrivals.clear()
        self.backlog.clear()

    def _walk_back(self, now):
        if now - self.lost_at < self.pause_s:
            return  # a short loss heals by itself
        if self.stepped_at is not None and now - self.stepped_at < RECORD_STEP_S - 1e-6:
            return
        if not self.backlog:
            if not self.record:
                self.stop("walked back all of the record, still no link")
                self.state = WAIT
                return
            vx, vy, yaw = self.record.pop()  # the newest first, each sign flipped
            n = own_pace(vx, vy, yaw)  # a step faster than OWN_MPS is walked as n slower ones
            self.backlog.extend([(-vx / n, -vy / n, -yaw / n)] * n)
        self._drive(*self.backlog.popleft())

    def _sample(self, now):
        """Add what the robot does now to the record. Standing still is not recorded."""
        if not self.moving:
            self.sampled_at = None
            if self.stood_at is None:
                self.stood_at = now
            # A rest with the link up starts a new record. The link works where the robot stands
            # and hears medbot, so there is no way back past this point. And in a long rest
            # someone may turn or move the robot with the vendor's pad: the old way back is void.
            elif self.record and now - self.stood_at >= self.rest_s and self.heard_at is not None and now - self.heard_at <= HEARD_S:
                self.record.clear()
            return
        self.stood_at = None
        if self.sampled_at is None or now - self.sampled_at >= RECORD_STEP_S - 1e-6:
            self.sampled_at = on_grid(self.sampled_at, now)
            self.record.append((self.axes[VX], self.axes[VY], self.axes[YAW]))

    def serve(self, should_run=lambda: True):
        log("listening on %s:%d, controller %s:%d, timeout %.0f ms" % (self.address + self.controller + (self.timeout_s * 1000,)))
        while should_run():
            ready, _, _ = select.select([self.sock], [], [], 0.02)
            if ready:
                try:
                    data, sender = self.sock.recvfrom(256)
                except OSError:
                    continue  # e.g. an ICMP error from an earlier send
                self.on_datagram(data, sender)
            self.tick()


def main(argv=None):
    p = argparse.ArgumentParser(description="Stop Cerber when medbot goes silent.")
    p.add_argument("--listen", default="0.0.0.0:43990", help="where medbot sends its commands")
    p.add_argument("--controller", default="192.168.1.120:43893", help="the motion controller's UDP address")
    p.add_argument("--timeout-ms", type=int, default=500, help="silence while walking before the watchdog stops the robot")
    p.add_argument("--max-vx", type=float, default=0.6, help="m/s, forward and back")
    p.add_argument("--max-vy", type=float, default=0.3, help="m/s, sideways")
    p.add_argument("--max-yaw", type=float, default=1.0, help="rad/s")
    p.add_argument("--walk-back", action="store_true", help="after a lost link, walk back the way the robot came until the link returns")
    p.add_argument("--record-s", type=float, default=10.0, help="how much movement to remember: the most the robot ever walks back")
    p.add_argument("--pause-ms", type=int, default=2000, help="silence after the stop before the walk back starts")
    p.add_argument("--probe-max-s", type=float, default=10.0, help="the longest 'look for connection' the watchdog accepts")
    a = p.parse_args(argv)

    dog = Watchdog(host_port(a.listen), host_port(a.controller), a.timeout_ms / 1000.0, (a.max_vx, a.max_vy, a.max_yaw),
                   walk_back=a.walk_back, record_s=a.record_s, pause_s=a.pause_ms / 1000.0, probe_max_s=min(a.probe_max_s, a.record_s))
    running = [True]

    def finish(signum, _frame):
        running[0] = False

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    try:
        dog.serve(lambda: running[0])
    finally:
        if dog.moving:
            dog.stop("the watchdog is shutting down")
        dog.close()


if __name__ == "__main__":
    main()
