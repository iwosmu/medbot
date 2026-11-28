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
  * With --walk-back, after a lost link it walks the robot back the way it
    came: slowly (--back-mps), in legs of about --leg-m, with a listen of
    --listen-s for the link after each one. It never walks farther back than
    the robot can have walked forward: see the record below.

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
# The fastest "look for connection" the watchdog walks, in m/s, forward and sideways, whatever
# the client asked: medbot's own cap for a look (PROBE_MPS). A live client's commands keep the
# --max-vx/--max-vy limits.
OWN_MPS = 0.3
# The walk back, by default. Measured on Cerber on 2026-11-28 (a staged cut, over Tailscale):
# at 0.3 m/s it walked back 3.34 m after 2.47 m forward, 35 % too far. Two causes:
#  * Backwards it covers more ground than forwards for the same command: 1.14 (walk back) to
#    1.20 (teleop) times as much, at 0.3 m/s. BACK_GAIN is above both, so it errs short.
#  * The record held what was asked, also while the robot stood or got going again. Now it
#    holds what the robot can have walked: speed follows the command with RAMP_S, and a
#    command counts only while velocities arrive (FRESH_S).
BACK_MPS = 0.15  # the top speed back, in m/s of ground; half the old 0.3
BACK_YAW = 0.5  # the top turn back, rad/s
BACK_GAIN = 1.25  # ground walked backwards per m/s asked; the command back is divided by it
RAMP_S = 0.3  # how slowly the robot's speed follows the command (first order); seen 0.25-0.3 s
FRESH_S = 0.25  # a velocity counts for the record this long after it arrived (medbot sends 10 a second)
LEG_M = 1.0  # one leg of the walk back, in m of ground
LISTEN_S = 5.0  # the stand after each leg, listening for the link
STILL = 1e-3  # m/s or rad/s: below this the robot stands, for the record

# What the watchdog is doing. medbot reads it from every ack.
#   DRIVE  passes medbot's commands on
#   BACK   the link is lost: waits, then walks back the way the robot came
#   WAIT   walked back: drops all driving until the person answers
#   PROBE  looks for connection in a direction the person chose
#   LISTEN between two legs of a walk back: stands and listens for the link
# In the ack, the state's high byte is the leg of the walk back (1, 2, ...) in BACK and LISTEN,
# and 0 in the pause before the first leg and in every other state.
DRIVE, BACK, WAIT, PROBE, LISTEN = 0, 1, 2, 3, 4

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


def walked(vx, vy, yaw, gain):
    """The ground a command covers: backwards the robot walks gain times as far."""
    return (vx * gain if vx < 0 else vx, vy, yaw)


def asked(vx, vy, yaw, gain):
    """The command that covers this ground: the inverse of walked()."""
    return (vx / gain if vx < 0 else vx, vy, yaw)


def back_rate(step, mps, yaw_rate):
    """The part of one recorded step the walk back covers in RECORD_STEP_S: 1 or less, so that
    neither the ground speed nor the turn goes over its top. Both scale together: same path."""
    vx, vy, yaw = step
    rate = 1.0
    ground = math.hypot(vx, vy)
    if ground > mps:
        rate = mps / ground
    if abs(yaw) > yaw_rate:
        rate = min(rate, yaw_rate / abs(yaw))
    return rate


def host_port(text):
    host, _, port = text.rpartition(":")
    return host, int(port)


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, file=sys.stderr, flush=True)


class Watchdog:
    def __init__(self, listen, controller, timeout_s=0.5, limits=(0.6, 0.3, 1.0), client_hold_s=2.0, clock=time.monotonic,
                 sock=None, walk_back=False, record_s=10.0, pause_s=2.0, link_back=(3, 1.0), probe_max_s=10.0, rest_s=5.0,
                 back_mps=BACK_MPS, back_yaw=BACK_YAW, back_gain=BACK_GAIN, ramp_s=RAMP_S, fresh_s=FRESH_S, leg_m=LEG_M,
                 listen_s=LISTEN_S):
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
        self.back_mps = back_mps
        self.back_yaw = back_yaw
        self.back_gain = back_gain
        self.ramp_s = ramp_s
        self.fresh_s = fresh_s
        self.leg_m = leg_m  # 0: one leg, no listens
        self.listen_s = listen_s
        self.stood_at = None  # since when the robot stands, in DRIVE
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(listen)
        self.sock = sock  # given: a test's or a simulation's stand-in
        self.address = self.sock.getsockname()
        # The last record_s of movement, oldest first: (vx, vy, yaw), what the robot can have
        # walked in each RECORD_STEP_S (backwards with the gain), not what it was asked.
        self.record = collections.deque(maxlen=int(round(record_s / RECORD_STEP_S)))
        self.recorded_at = collections.deque(maxlen=self.record.maxlen)  # when each sample was taken: for the log
        self.sampled_at = None
        self.speed = (0.0, 0.0, 0.0)  # the robot's speed as the record sees it: follows the command with ramp_s
        self.modelled_at = None
        self.since_sample = [0.0, 0.0, 0.0, 0.0]  # ground and turn since the last sample, and the time
        self.state = DRIVE
        self.beat = 0  # the last heartbeat passed on; the watchdog's own continue from it
        self.lost_at = None  # when the stop for a lost link went out
        self.stepped_at = None  # the watchdog's own last velocity
        self.arrivals = collections.deque()  # when the client was heard since the link was lost
        self.probe = None  # looking for connection: the (vx, vy, yaw) to walk with
        self.probe_until = None
        self.probe_lost = False  # the link went silent during this look
        self.part_left = 0.0  # of the recorded step the walk back is in: the part not walked yet
        self.step_back = None  # that step
        self.leg = 0  # the leg of the walk back: 0 in the pause before the first one
        self.leg_walked = 0.0  # m of ground in this leg
        self.listen_from = None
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

    def _ack_state(self):
        """The state for the ack: the leg in the high byte while walking back or listening."""
        if self.state in (BACK, LISTEN):
            return self.state | (min(self.leg, 255) << 8)
        return self.state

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
        if self.state in (BACK, LISTEN) and self._link_is_back(now):
            if self.leg == 0 and now - self.lost_at < self.pause_s:
                log("the link is back before the walk back: driving goes on")
                self._to(DRIVE)
            else:
                where = {True: " while listening after leg %d" % self.leg, False: " in leg %d" % self.leg}[self.state == LISTEN]
                self.stop("the link is back" + (where if self.leg else " at the end of the pause"))
                self._to(WAIT)
        took_over = False
        if self.state == PROBE:
            if len(data) in (VELOCITY.size, SIMPLE.size):
                self.stop("the person takes over")
                self._to(DRIVE)
                took_over = True
            elif self.probe_lost and self._link_is_back(now):
                self.stop("found the link")
                self._to(DRIVE)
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
            self._to(DRIVE)
        elif self.state == WAIT and self._start_probe(data, now):
            pass
        else:
            self.dropped += 1  # nothing drives the robot until the person answers
        try:
            self.sock.sendto(ACK.pack(ACK_MAGIC, 1, int(self.moving), self._ack_state(), self.count & 0xFFFFFFFF), sender)
        except OSError:
            pass  # the client is gone; the timeout handles it

    def tick(self):
        now = self.clock()
        if self.state == DRIVE:
            if self.moving and self.velocity_at is not None and now - self.velocity_at > self.timeout_s:
                self.stop("no velocity from %s for %.0f ms while walking" % (self.client, (now - self.velocity_at) * 1000))
                if self.walk_back and self.record:
                    self._lose_the_link(now)
            if self.state == DRIVE:
                self._sample(now)
        elif self.state in (BACK, LISTEN):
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
        self._to(PROBE)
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
                self._to(DRIVE)
            return
        if self.stepped_at is None or now - self.stepped_at >= RECORD_STEP_S - 1e-6:
            self._drive(*self.probe)
        self._model(now, self.probe)  # the look goes into the record as any walk: from standing, not at full speed
        self._record(now)

    def _to(self, state):
        """A new state. Out of a walk back, the robot stands: the record's speed starts from zero."""
        self.state = state
        self.speed = (0.0, 0.0, 0.0)
        self.modelled_at = None
        self.since_sample = [0.0, 0.0, 0.0, 0.0]
        self.sampled_at = None
        if state not in (BACK, LISTEN):
            self.leg = 0

    def _lose_the_link(self, now):
        ground = sum(math.hypot(vx, vy) for vx, vy, _ in self.record) * RECORD_STEP_S
        turn = sum(yaw for _, _, yaw in self.record) * RECORD_STEP_S
        oldest = now - self.recorded_at[0] if len(self.recorded_at) == len(self.record) and self.record else 0.0
        log("the record: %.2f m of ground, %.0f deg of turn (wire sign), %d steps, the oldest %.1f s ago"
            % (ground, math.degrees(turn), len(self.record), oldest))
        self._to(BACK)
        self.lost_at = now
        self.stepped_at = None
        self.arrivals.clear()  # kept from here on, across legs and listens
        self.step_back = None
        self.part_left = 0.0
        self.leg = 0
        self.leg_walked = 0.0

    def _walk_back(self, now):
        if now - self.lost_at < self.pause_s:
            return  # a short loss heals by itself
        if self.state == LISTEN:
            if now - self.listen_from < self.listen_s - 1e-6:
                return
            self.state = BACK
            self.leg += 1
            self.leg_walked = 0.0
            self.stepped_at = None
            log("no link: walking back, leg %d" % self.leg)
        if self.stepped_at is not None and now - self.stepped_at < RECORD_STEP_S - 1e-6:
            return
        if self.leg == 0:
            self.leg = 1
            self.leg_walked = 0.0
            log("walking back, leg 1, at %.2f m/s at most" % self.back_mps)
        # Walk one RECORD_STEP_S along the record, newest step first: as much of it as the top
        # speed and turn allow. The path is the record's; only the pace is slower.
        time_left = 1.0  # of this RECORD_STEP_S
        moved = [0.0, 0.0, 0.0]
        leg_left = self.leg_m - self.leg_walked if self.leg_m > 0 else float("inf")
        while time_left > 1e-9 and leg_left > 1e-9:
            if self.part_left <= 1e-9:
                if not self.record:
                    break
                self.step_back = self.record.pop()
                if self.recorded_at:
                    self.recorded_at.pop()
                self.part_left = 1.0
            rate = back_rate(self.step_back, self.back_mps, self.back_yaw)
            part = min(self.part_left, rate * time_left)
            ground = math.hypot(self.step_back[0], self.step_back[1]) * RECORD_STEP_S
            if ground > 0 and part * ground > leg_left:
                part = leg_left / ground
            for i in range(3):
                moved[i] -= self.step_back[i] * part
            self.part_left -= part
            time_left -= part / rate
            leg_left -= part * ground
            self.leg_walked += part * ground
        if any(abs(m) > 1e-9 for m in moved):
            self._drive(*asked(moved[0], moved[1], moved[2], self.back_gain))
            return
        if self.part_left <= 1e-9 and not self.record:
            self.stop("walked back all of the record, still no link")
            self._to(WAIT)
            return
        self.stop("leg %d walked back (%.2f m): listening for the link for %.0f s" % (self.leg, self.leg_walked, self.listen_s))
        self.state = LISTEN
        self.listen_from = now
        self.stepped_at = None

    def _model(self, now, command):
        """The robot's speed as the record sees it: it follows the command with ramp_s (from
        standing it does not start at full speed), backwards with the gain."""
        target = walked(command[0], command[1], command[2], self.back_gain)
        if self.modelled_at is None or self.ramp_s <= 0:
            dt = 0.0
            self.speed = target if self.ramp_s <= 0 else self.speed
        else:
            dt = now - self.modelled_at
            k = 1.0 - math.exp(-dt / self.ramp_s)
            self.speed = tuple(s + (t - s) * k for s, t in zip(self.speed, target))
        self.modelled_at = now
        acc = self.since_sample
        for i in range(3):
            acc[i] += self.speed[i] * dt
        acc[3] += dt

    def _record(self, now):
        """One sample every RECORD_STEP_S: the mean speed since the last one."""
        if self.sampled_at is not None and now - self.sampled_at < RECORD_STEP_S - 1e-6:
            return
        acc = self.since_sample
        if self.ramp_s <= 0 or acc[3] <= 0:
            step = self.speed  # no ramp: what was asked, as it is
        else:
            step = (acc[0] / acc[3], acc[1] / acc[3], acc[2] / acc[3])
        self.since_sample = [0.0, 0.0, 0.0, 0.0]
        self.sampled_at = on_grid(self.sampled_at, now)
        if max(abs(v) for v in step) >= STILL:
            self.record.append(step)
            self.recorded_at.append(now)

    def _sample(self, now):
        """Add what the robot does now to the record. Standing still is not recorded."""
        fresh = self.velocity_at is not None and now - self.velocity_at <= self.fresh_s + 1e-9
        command = (self.axes[VX], self.axes[VY], self.axes[YAW]) if self.moving and fresh else (0.0, 0.0, 0.0)
        self._model(now, command)
        if not self.moving:
            if self.stood_at is None:
                self.stood_at = now
            # A rest with the link up starts a new record. The link works where the robot stands
            # and hears medbot, so there is no way back past this point. And in a long rest
            # someone may turn or move the robot with the vendor's pad: the old way back is void.
            if self.record and now - self.stood_at >= self.rest_s and self.heard_at is not None and now - self.heard_at <= HEARD_S:
                self.record.clear()
                self.recorded_at.clear()
            if max(abs(v) for v in self.speed) < STILL:
                self.sampled_at = None
                self.since_sample = [0.0, 0.0, 0.0, 0.0]
                return
        else:
            self.stood_at = None
        self._record(now)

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


def options(argv=None):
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
    p.add_argument("--back-mps", type=float, default=BACK_MPS, help="the top speed of the walk back, m/s of ground (the path stays the record's)")
    p.add_argument("--back-yaw", type=float, default=BACK_YAW, help="the top turn of the walk back, rad/s")
    p.add_argument("--back-gain", type=float, default=BACK_GAIN, help="ground the robot walks backwards per m/s asked (1.14-1.20 measured on Cerber at 0.3 m/s)")
    p.add_argument("--leg-m", type=float, default=LEG_M, help="one leg of the walk back, m of ground; 0: all of it in one leg")
    p.add_argument("--listen-s", type=float, default=LISTEN_S, help="after each leg, stand this long and listen for the link")
    p.add_argument("--ramp-ms", type=int, default=int(RAMP_S * 1000), help="for the record: how slowly the robot's speed follows a command; 0: at once")
    p.add_argument("--fresh-ms", type=int, default=int(FRESH_S * 1000), help="for the record: a velocity counts this long after it arrived")
    a = p.parse_args(argv)
    for name in ("back_mps", "back_yaw", "back_gain"):
        if not getattr(a, name) > 0:
            p.error("--%s must be above 0" % name.replace("_", "-"))
    if a.leg_m < 0 or a.listen_s < 0 or a.ramp_ms < 0 or a.fresh_ms < 0:
        p.error("--leg-m, --listen-s, --ramp-ms and --fresh-ms cannot be below 0")
    return a


def main(argv=None):
    a = options(argv)

    dog = Watchdog(host_port(a.listen), host_port(a.controller), a.timeout_ms / 1000.0, (a.max_vx, a.max_vy, a.max_yaw),
                   walk_back=a.walk_back, record_s=a.record_s, pause_s=a.pause_ms / 1000.0, probe_max_s=min(a.probe_max_s, a.record_s),
                   back_mps=a.back_mps, back_yaw=a.back_yaw, back_gain=a.back_gain, leg_m=a.leg_m, listen_s=a.listen_s,
                   ramp_s=a.ramp_ms / 1000.0, fresh_s=a.fresh_ms / 1000.0)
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
