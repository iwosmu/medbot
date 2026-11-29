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
  * With --phone-link (and --walk-back), it also hears the phone on the robot,
    through onboard/phone_bridge.py on the Jetson (docs/phone-robot-link.md).
    The phone can only hold or stop, never start a movement: while the phone
    runs an interview the walk back waits (HOLD), and something near ahead
    ends a leg of the robot's own walking that goes forward.
  * With --odom-link (and --walk-back), it also hears the robot's own leg
    odometry, through onboard/odom_bridge.py on the Jetson. With fresh
    odometry the record is also the path the robot measured, and the walk back
    steers back along it to the place where the record began, never past it,
    whatever the robot's gain backwards. Odometry stale, jumping or missing:
    the walk back is the velocity record's, as without --odom-link.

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
#   HOLD   (--phone-link only) the link is lost and the phone runs an interview: the robot stays
# In the ack, the state's high byte is the leg of the walk back (1, 2, ...) in BACK, LISTEN and
# HOLD, and 0 in the pause before the first leg and in every other state.
DRIVE, BACK, WAIT, PROBE, LISTEN, HOLD = 0, 1, 2, 3, 4, 5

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

# --phone-link: the phone's state, from onboard/phone_bridge.py on the Jetson, on a port of its own
# (43991), so it never counts as medbot and never holds medbot's place as the one client.
# magic, version, interview, reason, person, ahead in m (NaN: not known, +inf: clear),
# ahead's age in ms (65535: not known), the interview's age in ms (2**32-1: not known), the phone's seq.
PHONE = struct.Struct("<8sBBBBfHII")
PHONE_MAGIC = b"MBWDphon"
# watchdog -> bridge, for each phone datagram: magic, version, state (as in ACK), phone datagrams heard.
PHONE_ACK = struct.Struct("<8sBHI")
PHONE_ACK_MAGIC = b"MBWDpack"
INTERVIEW_UNKNOWN, INTERVIEW_NONE, INTERVIEW_RUNNING, INTERVIEW_ENDED = 0, 1, 2, 3
AGE_UNKNOWN = 0xFFFF
PHONE_PORT = 43991
PHONE_RUNNING_S = 2.0  # a hold starts only on "interview running" heard this recently
PHONE_FRESH_S = 0.5  # "something ahead" counts this long after it arrived, from depth this old at most
PHONE_SILENT_S = 10.0  # a hold ends after this long without "interview running"
INTERVIEW_MAX_S = 600.0  # ASSUMED: the longest hold for one lost link, all holds together
PHONE_STOP_M = 0.6  # something nearer than this ahead ends a leg that goes forward

# --odom-link: the robot's leg odometry (/leg_odom2, odom -> base_link), from onboard/odom_bridge.py on
# the Jetson, on a port of its own (43992). Nothing is sent back. magic, version, flags (ODOM_YAW_IMU),
# 0, seq, the odometry's stamp in s (its own clock), x, y, z (NaN: not known), yaw: the odom frame, m and rad.
ODOM = struct.Struct("<8sBBHIddddd")
ODOM_MAGIC = b"MBWDodom"
ODOM_YAW_IMU = 1  # flag: the yaw is /imu/data's, turned into the odom frame by the bridge
ODOM_PORT = 43992
ODOM_STALE_S = 0.3  # ASSUMED: odometry older than this is not used (the bridge sends 25 a second)
ODOM_JUMP_M = 0.2  # ASSUMED: two readings further apart than this, plus 1 m/s of the time between them, are a jump
ODOM_JUMP_RAD = 0.5  # ASSUMED: the same for the yaw, plus 2 rad/s of the time between them
ODOM_LIE_M = 0.15  # ASSUMED: the body this much lower than where the record began: the robot lies down
ODOM_AHEAD_M = 0.25  # the walk back by odometry steers to the point of the path this far back
ODOM_REACH_M = 0.05  # a point of the path is reached this near
ODOM_END_M = 0.02  # the start of the record is reached this near (or when the robot is past it)
ODOM_REACH_RAD = 0.3  # and with the heading of that point this near (a turn on the spot is a point too)
ODOM_TURN_FIRST = 0.5  # rad: off the path's heading by more than this, the robot turns before it walks
ODOM_TURN_GAIN = 1.5  # rad/s of turn per rad off the path's heading
ODOM_SLOW_S = 1.5  # near the end the speed is the path left over this, so it does not overrun the start
ODOM_MIN_MPS = 0.03  # but not slower than this
ODOM_STUCK_S = 6.0  # no measured progress in a leg for this long: the walk back ends there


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


def wrap(a):
    """An angle in -pi..pi."""
    return math.atan2(math.sin(a), math.cos(a))


def odom_datagram(seq, stamp, x, y, yaw, z=float("nan"), flags=0):
    """One odometry datagram, as onboard/odom_bridge.py sends it (the simulations use this)."""
    return ODOM.pack(ODOM_MAGIC, 1, flags, 0, seq & 0xFFFFFFFF, stamp, x, y, z, yaw)


def host_port(text):
    host, _, port = text.rpartition(":")
    return host, int(port)


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, file=sys.stderr, flush=True)


class Watchdog:
    def __init__(self, listen, controller, timeout_s=0.5, limits=(0.6, 0.3, 1.0), client_hold_s=2.0, clock=time.monotonic,
                 sock=None, walk_back=False, record_s=10.0, pause_s=2.0, link_back=(3, 1.0), probe_max_s=10.0, rest_s=5.0,
                 back_mps=BACK_MPS, back_yaw=BACK_YAW, back_gain=BACK_GAIN, ramp_s=RAMP_S, fresh_s=FRESH_S, leg_m=LEG_M,
                 listen_s=LISTEN_S, phone_listen=None, phone_sock=None, phone_from=None, phone_silent_s=PHONE_SILENT_S,
                 interview_max_s=INTERVIEW_MAX_S, phone_stop_m=PHONE_STOP_M, odom_listen=None, odom_sock=None, odom_from=None,
                 odom_stale_s=ODOM_STALE_S, odom_lie_m=ODOM_LIE_M):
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
        # --phone-link. Off: phone_sock is None, and none of this is ever used.
        if phone_sock is None and phone_listen is not None:
            phone_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            phone_sock.bind(phone_listen)
        self.phone_sock = phone_sock
        self.phone_from = phone_from  # only datagrams from this host count; None: any
        self.phone_silent_s = phone_silent_s
        self.interview_max_s = interview_max_s
        self.phone_stop_m = phone_stop_m
        self.phone_at = None  # the last good phone datagram arrived
        self.phone_count = 0
        self.phone_bad = 0
        self.interview = INTERVIEW_UNKNOWN  # as the last phone datagram said
        self.running_at = None  # the last "interview running" arrived
        self.ahead = None  # m to the nearest thing ahead (inf: clear), None: not known
        self.ahead_at = None  # when the depth behind it was taken, on this clock (about)
        self.hold_from = None
        self.held_s = 0.0  # holds so far in this lost link, all together
        self.hold_link = False  # the link came back during this hold
        self.blocks = 0  # legs and looks ended by something ahead
        # --odom-link. Off: odom_sock is None, and none of this is ever used.
        if odom_sock is None and odom_listen is not None:
            odom_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            odom_sock.bind(odom_listen)
        self.odom_sock = odom_sock
        self.odom_from = odom_from  # only datagrams from this host count; None: any
        self.odom_stale_s = odom_stale_s
        self.odom_lie_m = odom_lie_m
        self.odom = None  # the last good reading: (x, y, yaw, z) in the odom frame
        self.odom_at = None  # when it arrived, on this clock
        self.odom_seq = None
        self.odom_stamp = None
        self.odom_count = 0
        self.odom_bad = 0
        self.odom_jumps = 0
        # The record's path as the odometry measured it, in step with the record: the pose where the
        # record's oldest step began, then the pose at the end of each step (one more than the record).
        self.path = collections.deque(maxlen=self.record.maxlen + 1)
        self.path_ok = True  # the path covers all of the record: fresh odometry all along, no jump
        self.path_why = None  # why not, for the log
        self.path_from = None  # the pose at the last sample, or while standing: where the next record begins
        self.back_mode = None  # the walk back under way: "odometry" or "velocity record"
        self.odom_last = None  # walking back by odometry: (x, y, time) at the last command
        self.odom_asked = 0.0  # the ground speed asked then, m/s
        self.odom_gain = None  # measured ground per m/s asked, walking back (an average)
        self.odom_best = None  # the least path left in this leg, and when
        self.odom_best_at = None

    @property
    def moving(self):
        return any(v != 0.0 for v in self.axes.values())

    def close(self):
        self.sock.close()
        if self.phone_sock is not None:
            self.phone_sock.close()
        if self.odom_sock is not None:
            self.odom_sock.close()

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
        """The state for the ack: the leg in the high byte while walking back, listening or holding."""
        if self.state in (BACK, LISTEN, HOLD):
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
        if self.state == HOLD and not self.hold_link and self._link_is_back(now):
            self.hold_link = True
            log("the link is back during the hold: the robot stays until the interview ends, or the person drives")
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
                if self.odom_sock is not None and len(frame) == SIMPLE.size and SIMPLE.unpack(frame)[0] == STAND_SIT:
                    self._drop_record("medbot's stand/sit went to the robot: it lies down or gets up")
        elif self.state == WAIT and data == RESUME:
            log("the person stays in teleop")
            self._to(DRIVE)
        elif self.state == HOLD and data == RESUME and self.hold_link:
            log("the person drives again: the hold ends")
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
        elif self.state == HOLD:
            self._holding(now)

    # --- the phone (--phone-link) -------------------------------------------------

    def on_phone(self, data, sender):
        """A datagram from the phone bridge. It changes no state by itself: tick() and the
        walk back read what it said. It can only hold or stop the robot's own walking."""
        if self.phone_from is not None and sender[0] != self.phone_from:
            self.phone_bad += 1
            return
        if len(data) != PHONE.size:
            self.phone_bad += 1
            return
        magic, version, interview, _reason, _person, ahead, ahead_ms, _since_ms, _seq = PHONE.unpack(data)
        if magic != PHONE_MAGIC or version != 1:
            self.phone_bad += 1
            return
        now = self.clock()
        if self.phone_at is None or now - self.phone_at > self.phone_silent_s:
            log("the phone is heard (%s)" % (sender,))
        self.phone_at = now
        self.phone_count += 1
        if interview not in (INTERVIEW_NONE, INTERVIEW_RUNNING, INTERVIEW_ENDED):
            interview = INTERVIEW_UNKNOWN
        if interview != self.interview:
            log("the phone: interview %s" % ("not known", "none", "running", "ended")[interview])
        self.interview = interview
        if interview == INTERVIEW_RUNNING:
            self.running_at = now
        if math.isnan(ahead) or ahead < 0 or ahead_ms == AGE_UNKNOWN:
            self.ahead, self.ahead_at = None, None  # not known: changes nothing
        else:
            self.ahead, self.ahead_at = ahead, now - ahead_ms / 1000.0
        try:
            self.phone_sock.sendto(PHONE_ACK.pack(PHONE_ACK_MAGIC, 1, self._ack_state(), self.phone_count & 0xFFFFFFFF), sender)
        except OSError:
            pass

    # --- the robot's leg odometry (--odom-link) ---------------------------------------

    def on_odom(self, data, sender):
        """A datagram from the odometry bridge. It changes no state by itself: the record and the
        walk back read it. A jump (a reset of the odom frame) voids the path of this record."""
        if self.odom_from is not None and sender[0] != self.odom_from:
            self.odom_bad += 1
            return
        if len(data) != ODOM.size:
            self.odom_bad += 1
            return
        magic, version, _flags, _, seq, stamp, x, y, z, yaw = ODOM.unpack(data)
        if magic != ODOM_MAGIC or version != 1 or not all(math.isfinite(v) for v in (stamp, x, y, yaw)):
            self.odom_bad += 1
            return
        now = self.clock()
        restarted_at_1 = seq == 1 and self.odom_seq is not None and (self.odom_seq != 1 or stamp != self.odom_stamp)
        if self.odom_at is None or now - self.odom_at > 1.0:
            log("the odometry is heard, from %s" % (sender[0],))
            if self.odom_at is not None:
                self._void_path("the odometry was silent for %.1f s" % (now - self.odom_at))
        elif not restarted_at_1 and self.odom_seq is not None and (self.odom_seq - seq) & 0xFFFFFFFF < 16:
            self.odom_bad += 1  # the same one again, or an old one late: dropped
            return
        if self.odom is not None and self.odom_at is not None:
            gap = now - self.odom_at
            px, py, pyaw, _ = self.odom
            moved = math.hypot(x - px, y - py)
            turned = abs(wrap(yaw - pyaw))
            restarted = restarted_at_1 or seq == self.odom_seq or (seq - self.odom_seq) & 0xFFFFFFFF > 0x7FFFFFFF
            if restarted or moved > ODOM_JUMP_M + 1.0 * gap or turned > ODOM_JUMP_RAD + 2.0 * gap:
                self.odom_jumps += 1
                why = ("the odometry restarted (seq %d after %d)" % (seq, self.odom_seq) if restarted else
                       "the odometry jumped %.2f m, %.0f deg in %.2f s (the odom frame reset?)" % (moved, math.degrees(turned), gap))
                self._void_path(why)
        self.odom = (x, y, yaw, z)
        self.odom_at = now
        self.odom_seq = seq
        self.odom_stamp = stamp
        self.odom_count += 1
        if (self.state == DRIVE and self.path and self.odom_lie_m > 0 and math.isfinite(z)
                and math.isfinite(self.path[0][3]) and z < self.path[0][3] - self.odom_lie_m):
            self._drop_record("the body is %.2f m lower than where the record began: the robot lies down" % (self.path[0][3] - z))

    def _odom_pose(self, now):
        """The robot's pose (x, y, yaw, z) in the odom frame, or None when the odometry is stale or missing."""
        if self.odom is None or now - self.odom_at > self.odom_stale_s + 1e-9:
            return None
        return self.odom

    def _odom_stale(self, now):
        """Why the odometry cannot be used now, or None."""
        if self.odom is None:
            return "no odometry heard"
        if now - self.odom_at > self.odom_stale_s + 1e-9:
            return "the odometry is stale (%.2f s old)" % (now - self.odom_at)
        return None

    def _void_path(self, why):
        """The path cannot be trusted for this record: the walk back is the velocity record's."""
        if self.path_ok and self.record:
            log("the odometry path is void for this record: %s" % why)
        self.path.clear()
        self.path_ok = False
        self.path_why = why
        self.path_from = None

    def _drop_record(self, why):
        """The robot lay down, or got up: its way back is void, the velocity record's too."""
        if self.record:
            log("the record is dropped: %s" % why)
        self.record.clear()
        self.recorded_at.clear()
        self.path.clear()
        self.path_ok = True
        self.path_why = None
        self.path_from = self._odom_pose(self.clock())

    def _path_step(self, now):
        """Before a step goes into the record: the path gets the pose where it ends."""
        if not self.record:  # a new record: a new path with it
            self.path.clear()
            self.path_ok = True
            self.path_why = None
        if not self.path_ok:
            return
        pose = self._odom_pose(now)
        if pose is None:
            self._void_path(self._odom_stale(now) + " while the robot walked")
            return
        if not self.record:
            if self.path_from is None:
                self._void_path("no odometry where the robot started")
                return
            self.path.append(self.path_from)
        elif len(self.path) != len(self.record) + 1:
            self._void_path("the path does not cover the record")
            return
        self.path.append(pose)

    def _path_usable(self, now):
        """Why the walk back cannot go by odometry now, or None: it can."""
        if not self.path_ok:
            return self.path_why or "the path is void"
        stale = self._odom_stale(now)
        if stale:
            return stale
        if len(self.path) != len(self.record) + 1 or len(self.path) < 2:
            return "the path does not cover the record"
        return None

    def _path_left(self, x, y):
        """m of path from (x, y) back to where the record began, through the next point back."""
        p = self.path
        if len(p) < 2:
            return math.hypot(p[0][0] - x, p[0][1] - y) if p else 0.0
        left = math.hypot(p[-2][0] - x, p[-2][1] - y)
        for i in range(len(p) - 2, 0, -1):
            left += math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1])
        return left

    def _path_reached(self, x, y, yaw):
        """Drop the points of the path the robot has reached, and the record's steps with them. A point
        is reached when the robot is near it with its heading, or has walked past it along the path."""
        p = self.path
        while len(p) >= 2:
            fx, fy, _, _ = p[-1]
            tx, ty, tyaw, _ = p[-2]
            sx, sy = tx - fx, ty - fy
            seg = math.hypot(sx, sy)
            last = len(p) == 2  # the start of the record: never past it, heading or not
            near = math.hypot(tx - x, ty - y) <= (ODOM_END_M if last else ODOM_REACH_M) and (last or abs(wrap(tyaw - yaw)) <= ODOM_REACH_RAD)
            past = seg > 1e-6 and ((x - fx) * sx + (y - fy) * sy) / seg >= seg and (last or abs(wrap(tyaw - yaw)) <= ODOM_REACH_RAD)
            if not (near or past):
                return
            p.pop()
            if self.record:
                self.record.pop()
                if self.recorded_at:
                    self.recorded_at.pop()

    def _path_target(self, x, y):
        """The point to steer to: back along the path, the first one ODOM_AHEAD_M away or the record's
        start; and the heading the path had at its next point."""
        p = self.path
        heading = p[-2][2] if len(p) >= 2 else p[0][2]
        for i in range(len(p) - 2, -1, -1):
            if math.hypot(p[i][0] - x, p[i][1] - y) >= ODOM_AHEAD_M:
                return p[i][0], p[i][1], heading
        return p[0][0], p[0][1], heading

    def _steer_back(self, now, x, y, yaw):
        """The command toward the path, in the robot's frame: (vx, vy, yaw rate to the left), ground speed at
        most back_mps by the odometry. Measured, not asked: no BACK_GAIN."""
        tx, ty, theading = self._path_target(x, y)
        dx, dy = tx - x, ty - y
        bx = math.cos(yaw) * dx + math.sin(yaw) * dy
        by = -math.sin(yaw) * dx + math.cos(yaw) * dy
        off = wrap(theading - yaw)
        w = max(-self.back_yaw, min(self.back_yaw, ODOM_TURN_GAIN * off))
        far = math.hypot(bx, by)
        speed = min(self.back_mps, max(ODOM_MIN_MPS, self._path_left(x, y) / ODOM_SLOW_S))
        speed = min(speed, far / RECORD_STEP_S)  # never asked past the point it steers to
        if abs(off) > ODOM_TURN_FIRST or far < 1e-6:
            speed = 0.0
        if self.odom_gain is not None and self.odom_gain > 1.0:
            speed /= self.odom_gain  # the robot covers more ground than asked: ask less
        vx, vy = (bx / far * speed, by / far * speed) if far > 1e-6 else (0.0, 0.0)
        vy = max(-self.limits[VY], min(self.limits[VY], vy))
        return vx, vy, w

    def _walk_back_by_odometry(self, now):
        """One RECORD_STEP_S of the walk back by odometry. True: a command went out. False: the leg or
        the path is done (the caller stops the robot)."""
        x, y, yaw, _ = self.odom
        if self.odom_last is not None:
            lx, ly, lt = self.odom_last
            d = math.hypot(x - lx, y - ly)
            self.leg_walked += d
            if self.odom_asked >= 0.05 and now > lt:
                # Below 0.9 the robot is still getting going (it follows a command with a lag), or it
                # walks slower than asked, which needs no correction: only a robot that does at least
                # what it was asked counts. So the first second of the first leg can be faster than
                # back_mps by the robot's gain, until it is measured.
                ratio = d / (self.odom_asked * (now - lt))
                if 0.9 <= ratio <= 3.0:
                    self.odom_gain = ratio if self.odom_gain is None else 0.8 * self.odom_gain + 0.2 * ratio
        self._path_reached(x, y, yaw)
        self.odom_last = (x, y, now)
        self.odom_asked = 0.0
        if len(self.path) < 2:
            return False
        # Progress: path left, and the turn left to the heading of the next point (a turn on the spot is progress too).
        left = self._path_left(x, y) + ODOM_AHEAD_M * abs(wrap(self.path[-2][2] - yaw))
        if self.odom_best is None or left < self.odom_best - 0.02:
            self.odom_best, self.odom_best_at = left, now
        if self.leg_m > 0 and self.leg_walked >= self.leg_m:
            return False
        if now - self.odom_best_at > ODOM_STUCK_S:
            return False
        vx, vy, w = self._steer_back(now, x, y, yaw)
        self.odom_asked = math.hypot(vx, vy)
        self._drive(vx, vy, -w)  # the wire's yaw is to the right
        return True

    def _interview_running(self, now):
        """The phone said "interview running" lately, and the holds of this lost link have time left."""
        return (self.phone_sock is not None and self.interview == INTERVIEW_RUNNING and self.running_at is not None
                and now - self.running_at <= PHONE_RUNNING_S and self.held_s < self.interview_max_s)

    def _near_ahead(self, now):
        """A fresh report of something nearer than phone_stop_m ahead. Stale or missing: False."""
        return (self.phone_sock is not None and self.ahead is not None and self.ahead < self.phone_stop_m
                and now - self.phone_at <= PHONE_FRESH_S and now - self.ahead_at <= PHONE_FRESH_S)

    def _back_goes_forward(self):
        """The next part of the walk back moves the robot forward, where the phone looks. The walk
        back reverses the record: only a step the robot walked backwards comes back forward."""
        if self.back_mode == "odometry" and self.odom is not None and len(self.path) >= 2:
            x, y, yaw, _ = self.odom
            tx, ty, _ = self._path_target(x, y)
            return math.cos(yaw) * (tx - x) + math.sin(yaw) * (ty - y) >= 0.01
        step = self.step_back if self.part_left > 1e-9 else (self.record[-1] if self.record else None)
        return step is not None and -step[0] >= STILL

    def _hold(self, now, why):
        """The link is lost and the phone runs an interview: the robot stays."""
        if self.moving:
            self.stop(why)
        else:
            log("HOLD:", why)
        self._to(HOLD)
        self.hold_from = now
        self.hold_link = False
        self.stepped_at = None
        self.odom_last = None  # by odometry: the progress of the next leg counts from its own start
        self.odom_best = None

    def _holding(self, now):
        held = self.held_s + now - self.hold_from
        if self.interview in (INTERVIEW_ENDED, INTERVIEW_NONE):
            why = "the phone says the interview %s" % ("ended" if self.interview == INTERVIEW_ENDED else "is not running")
        elif self.running_at is None or now - self.running_at >= self.phone_silent_s:
            why = "no 'interview running' from the phone for %.0f s" % self.phone_silent_s
        elif held >= self.interview_max_s:
            why = "the longest hold is up (%.0f s)" % self.interview_max_s
        else:
            return
        self.held_s = held
        if self.hold_link and self.heard_at is not None and now - self.heard_at <= HEARD_S:
            log("the hold ends: %s. The link is back: waiting for the person's answer" % why)
            self._to(WAIT)
            return
        log("the hold ends: %s. No link: the walk back goes on" % why)
        self._to(BACK)
        self.stepped_at = None
        if self.leg > 0:  # the hold ended a leg, or came in a listen: the next leg
            self.leg += 1
            self.leg_walked = 0.0
            log("no link: walking back, leg %d" % self.leg)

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
        if self.probe[0] >= STILL and self._near_ahead(now):  # the phone looks forward: only a look that goes forward
            self.blocks += 1
            if self.probe_lost:
                self.stop("something %.2f m ahead (the phone): the look ends; no link: walking back" % self.ahead)
                self._lose_the_link(now)
            else:
                self.stop("something %.2f m ahead (the phone): the look ends" % self.ahead)
                self._to(DRIVE)
            return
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
        if state not in (BACK, LISTEN, HOLD):
            self.leg = 0

    def _lose_the_link(self, now):
        ground = sum(math.hypot(vx, vy) for vx, vy, _ in self.record) * RECORD_STEP_S
        turn = sum(yaw for _, _, yaw in self.record) * RECORD_STEP_S
        oldest = now - self.recorded_at[0] if len(self.recorded_at) == len(self.record) and self.record else 0.0
        log("the record: %.2f m of ground, %.0f deg of turn (wire sign), %d steps, the oldest %.1f s ago"
            % (ground, math.degrees(turn), len(self.record), oldest))
        self.back_mode = "velocity record"
        if self.odom_sock is not None:
            why = self._path_usable(now)
            if why is None:
                self.back_mode = "odometry"
                x, y, _, _ = self.odom
                p0 = self.path[0]
                log("the walk back by odometry: %.2f m of measured path, %d points, to where the record began, %.2f m from here"
                    % (self._path_left(x, y), len(self.path), math.hypot(p0[0] - x, p0[1] - y)))
            else:
                log("the walk back by the velocity record: %s" % why)
        self.odom_last = None
        self.odom_asked = 0.0
        self.odom_gain = None
        self.odom_best = None
        self._to(BACK)
        self.lost_at = now
        self.stepped_at = None
        self.arrivals.clear()  # kept from here on, across legs and listens
        self.step_back = None
        self.part_left = 0.0
        self.leg = 0
        self.leg_walked = 0.0
        self.held_s = 0.0

    def _walk_back(self, now):
        if now - self.lost_at < self.pause_s:
            return  # a short loss heals by itself
        if self.state == LISTEN:
            if now - self.listen_from < self.listen_s - 1e-6:
                return
            if self._interview_running(now):
                self._hold(now, "the phone runs an interview: the robot stays after leg %d" % self.leg)
                return
            if self._near_ahead(now) and self._back_goes_forward():
                self.listen_from = now  # still something in the way: listen once more
                log("something %.2f m ahead (the phone): listening once more after leg %d" % (self.ahead, self.leg))
                return
            self.state = BACK
            self.leg += 1
            self.leg_walked = 0.0
            self.stepped_at = None
            self.odom_last = None
            self.odom_best = None
            log("no link: walking back, leg %d" % self.leg)
        if self.stepped_at is not None and now - self.stepped_at < RECORD_STEP_S - 1e-6:
            return
        if self.back_mode == "odometry":
            why = self._path_usable(now) if len(self.path) >= 2 else None
            if why is not None:
                log("the walk back goes on by the velocity record: %s" % why)
                self.back_mode = "velocity record"
                self.step_back = None
                self.part_left = 0.0
        if self._interview_running(now):
            self._hold(now, "the phone runs an interview: the robot stays" + (" (in leg %d)" % self.leg if self.leg else ""))
            return
        if self._near_ahead(now) and self._back_goes_forward():
            self.blocks += 1
            if self.leg:
                why = "something %.2f m ahead (the phone): leg %d ends, listening for the link" % (self.ahead, self.leg)
            else:
                why = "something %.2f m ahead (the phone): the walk back waits, listening for the link" % self.ahead
            if self.moving:
                self.stop(why)
            else:
                log(why)
            self.state = LISTEN
            self.listen_from = now
            self.stepped_at = None
            return
        if self.leg == 0:
            self.leg = 1
            self.leg_walked = 0.0
            self.odom_last = None
            self.odom_best = None
            log("walking back, leg 1, at %.2f m/s at most, by the %s" % (self.back_mps, self.back_mode))
        if self.back_mode == "odometry":
            if self._walk_back_by_odometry(now):
                return
            x, y, _, _ = self.odom
            if len(self.path) < 2:
                p0 = self.path[0] if self.path else (x, y)
                self.stop("walked back by odometry to where the record began (%.2f m from it), still no link%s"
                          % (math.hypot(p0[0] - x, p0[1] - y), self._gain_words()))
                self.record.clear()
                self.recorded_at.clear()
                self.path.clear()
                self._to(WAIT)
                return
            if now - self.odom_best_at > ODOM_STUCK_S:
                self.stop("no progress by odometry for %.0f s in leg %d, %.2f m of path left: the walk back ends here"
                          % (ODOM_STUCK_S, self.leg, self._path_left(x, y)))
                self._to(WAIT)
                return
            self.stop("leg %d walked back by odometry (%.2f m measured%s): listening for the link for %.0f s"
                      % (self.leg, self.leg_walked, self._gain_words(), self.listen_s))
            self.state = LISTEN
            self.listen_from = now
            self.stepped_at = None
            return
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
                if len(self.path) > len(self.record) + 1:
                    self.path.pop()  # in step with the record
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
            self.stop("walked back all of the record, still no link" + (" (by the velocity record)" if self.odom_sock is not None else ""))
            self._to(WAIT)
            return
        self.stop("leg %d walked back (%.2f m): listening for the link for %.0f s" % (self.leg, self.leg_walked, self.listen_s))
        self.state = LISTEN
        self.listen_from = now
        self.stepped_at = None

    def _gain_words(self):
        if self.odom_gain is None:
            return ""
        return "; it walked %.2f times what it was asked" % self.odom_gain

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
            if self.odom_sock is not None:
                self._path_step(now)
            self.record.append(step)
            self.recorded_at.append(now)
        if self.odom_sock is not None:
            self.path_from = self._odom_pose(now)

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
                self.path.clear()
                self.path_ok = True
                self.path_why = None
            if max(abs(v) for v in self.speed) < STILL:
                self.sampled_at = None
                self.since_sample = [0.0, 0.0, 0.0, 0.0]
                if self.odom_sock is not None:
                    self.path_from = self._odom_pose(now)  # it stands here: a new record begins here
                return
        else:
            self.stood_at = None
        self._record(now)

    def serve(self, should_run=lambda: True):
        log("listening on %s:%d, controller %s:%d, timeout %.0f ms" % (self.address + self.controller + (self.timeout_s * 1000,)))
        socks = [self.sock]
        if self.phone_sock is not None:
            log("the phone link on %s:%d" % self.phone_sock.getsockname())
            socks.append(self.phone_sock)
        if self.odom_sock is not None:
            log("the odometry link on %s:%d" % self.odom_sock.getsockname())
            socks.append(self.odom_sock)
        while should_run():
            ready, _, _ = select.select(socks, [], [], 0.02)
            if self.sock in ready:
                try:
                    data, sender = self.sock.recvfrom(256)
                except OSError:
                    continue  # e.g. an ICMP error from an earlier send
                self.on_datagram(data, sender)
            if self.phone_sock is not None and self.phone_sock in ready:
                try:
                    data, sender = self.phone_sock.recvfrom(256)
                except OSError:
                    data = None
                if data is not None:
                    self.on_phone(data, sender)
            if self.odom_sock is not None and self.odom_sock in ready:
                try:
                    data, sender = self.odom_sock.recvfrom(256)
                except OSError:
                    data = None
                if data is not None:
                    self.on_odom(data, sender)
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
    p.add_argument("--phone-link", metavar="HOST:PORT", help="hear the phone bridge here (UDP, e.g. the inner network's address:%d); off by default. Needs --walk-back" % PHONE_PORT)
    p.add_argument("--phone-from", metavar="HOST", help="with --phone-link: only datagrams from this host (the Jetson) count")
    p.add_argument("--phone-silent-s", type=float, default=PHONE_SILENT_S, help="with --phone-link: a hold ends after this long without 'interview running'")
    p.add_argument("--interview-max-s", type=float, default=INTERVIEW_MAX_S, help="with --phone-link: the longest hold for one lost link, all holds together (600 s: ASSUMED)")
    p.add_argument("--phone-stop-m", type=float, default=PHONE_STOP_M, help="with --phone-link: something nearer than this ahead ends a leg that goes forward")
    p.add_argument("--odom-link", metavar="HOST:PORT", help="hear the leg odometry bridge here (UDP, e.g. the inner network's address:%d; a bare PORT: every address); off by default. Needs --walk-back" % ODOM_PORT)
    p.add_argument("--odom-from", metavar="HOST", help="with --odom-link: only datagrams from this host (the Jetson) count")
    p.add_argument("--odom-stale-ms", type=int, default=int(ODOM_STALE_S * 1000), help="with --odom-link: odometry older than this is not used (300: ASSUMED)")
    p.add_argument("--odom-lie-m", type=float, default=ODOM_LIE_M, help="with --odom-link: the body this much lower than where the record began drops the record (0: off; 0.15: ASSUMED)")
    a = p.parse_args(argv)
    for name in ("back_mps", "back_yaw", "back_gain"):
        if not getattr(a, name) > 0:
            p.error("--%s must be above 0" % name.replace("_", "-"))
    if a.leg_m < 0 or a.listen_s < 0 or a.ramp_ms < 0 or a.fresh_ms < 0:
        p.error("--leg-m, --listen-s, --ramp-ms and --fresh-ms cannot be below 0")
    if a.phone_link is not None and not a.walk_back:
        p.error("--phone-link only holds or stops the walk back: it needs --walk-back")
    if a.odom_link is not None and not a.walk_back:
        p.error("--odom-link only steers the walk back: it needs --walk-back")
    if a.odom_stale_ms <= 0 or a.odom_lie_m < 0:
        p.error("--odom-stale-ms must be above 0 and --odom-lie-m cannot be below 0")
    for name in ("phone_silent_s", "interview_max_s", "phone_stop_m"):
        if not getattr(a, name) >= 0:
            p.error("--%s cannot be below 0" % name.replace("_", "-"))
    return a


def main(argv=None):
    a = options(argv)

    dog = Watchdog(host_port(a.listen), host_port(a.controller), a.timeout_ms / 1000.0, (a.max_vx, a.max_vy, a.max_yaw),
                   walk_back=a.walk_back, record_s=a.record_s, pause_s=a.pause_ms / 1000.0, probe_max_s=min(a.probe_max_s, a.record_s),
                   back_mps=a.back_mps, back_yaw=a.back_yaw, back_gain=a.back_gain, leg_m=a.leg_m, listen_s=a.listen_s,
                   ramp_s=a.ramp_ms / 1000.0, fresh_s=a.fresh_ms / 1000.0,
                   phone_listen=host_port(a.phone_link) if a.phone_link else None, phone_from=a.phone_from,
                   phone_silent_s=a.phone_silent_s, interview_max_s=a.interview_max_s, phone_stop_m=a.phone_stop_m,
                   odom_listen=host_port(a.odom_link) if a.odom_link else None, odom_from=a.odom_from,
                   odom_stale_s=a.odom_stale_ms / 1000.0, odom_lie_m=a.odom_lie_m)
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
