#!/usr/bin/env python3
"""medbot's watchdog, for the computer on top of Cerber.

It is a relay. medbot sends its commands here, not to the motion controller.
The watchdog checks each one and passes it on. When the robot walks and
nothing comes from medbot for --timeout-ms, the watchdog stops the robot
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

# medbot -> watchdog: "are you there", answered but not passed on.
PING = b"MBWDping"
# watchdog -> medbot: magic, version, moving flag, pad, datagram counter.
ACK = struct.Struct("<4sBBHI")
ACK_MAGIC = b"MBWD"


def stop_frames():
    """The stop medbot also sends: three zero velocities, then manual mode."""
    zero = [VELOCITY.pack(VX, 8, 1, 0.0), VELOCITY.pack(VY, 8, 1, 0.0), VELOCITY.pack(YAW, 8, 1, -0.0)]
    return zero * ZERO_REPEATS + [SIMPLE.pack(MANUAL_MODE, 0, 0)]


def host_port(text):
    host, _, port = text.rpartition(":")
    return host, int(port)


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, file=sys.stderr, flush=True)


class Watchdog:
    def __init__(self, listen, controller, timeout_s=0.5, limits=(0.6, 0.3, 1.0), client_hold_s=2.0, clock=time.monotonic,
                 sock=None, walk_back=False, record_s=10.0, pause_s=2.0, link_back=(3, 1.0), probe_max_s=10.0):
        self.controller = controller
        self.timeout_s = timeout_s
        self.limits = {VX: limits[0], VY: limits[1], YAW: limits[2]}
        self.client_hold_s = client_hold_s
        self.clock = clock
        self.walk_back = walk_back
        self.pause_s = pause_s
        self.link_back = link_back
        self.probe_max_s = probe_max_s
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(listen)
        self.sock = sock  # given: a test's or a simulation's stand-in
        self.address = self.sock.getsockname()
        # The last record_s of movement, oldest first: (vx, vy, yaw) as passed on.
        self.record = collections.deque(maxlen=int(round(record_s / RECORD_STEP_S)))
        self.sampled_at = None
        self.client = None
        self.heard_at = None  # last datagram from the client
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

    def check(self, data):
        """The datagram to pass on, or None to drop it."""
        if len(data) == VELOCITY.size:
            code, size, kind, value = VELOCITY.unpack(data)
            if code not in self.limits or size != 8 or kind != 1 or not math.isfinite(value):
                return None
            limit = self.limits[code]
            value = max(-limit, min(limit, value))
            self.axes[code] = value
            return VELOCITY.pack(code, 8, 1, value)
        if len(data) == SIMPLE.size:
            code, _, kind = SIMPLE.unpack(data)
            if code in PASS_SIMPLE and kind == 0:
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
        if data != PING:
            frame = self.check(data)
            if frame is None:
                self.dropped += 1
            else:
                self._send([frame])
        try:
            self.sock.sendto(ACK.pack(ACK_MAGIC, 1, int(self.moving), 0, self.count & 0xFFFFFFFF), sender)
        except OSError:
            pass  # the client is gone; the timeout handles it

    def tick(self):
        now = self.clock()
        if self.moving and self.heard_at is not None and now - self.heard_at > self.timeout_s:
            self.stop("nothing from %s for %.0f ms while walking" % (self.client, (now - self.heard_at) * 1000))
        self._sample(now)

    def _sample(self, now):
        """Add what the robot does now to the record. Standing still is not recorded."""
        if not self.moving:
            self.sampled_at = None
        elif self.sampled_at is None or now - self.sampled_at >= RECORD_STEP_S - 1e-6:
            self.sampled_at = now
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
    a = p.parse_args(argv)

    dog = Watchdog(host_port(a.listen), host_port(a.controller), a.timeout_ms / 1000.0, (a.max_vx, a.max_vy, a.max_yaw))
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
