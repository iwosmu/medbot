"""Tests for the watchdog. Standard library only, so they run on the robot's Python too:

    python3 -m unittest onboard/test_watchdog.py
"""

import math
import os
import socket
import struct
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import medbot_watchdog as wd  # noqa: E402


class Controller:
    """A stand-in for the motion controller: records what reaches it."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.address = self.sock.getsockname()

    def drain(self):
        out = []
        while True:
            try:
                out.append(self.sock.recv(64))
            except socket.timeout:
                return out


def vel(code, value):
    return wd.VELOCITY.pack(code, 8, 1, value)


def simple(code):
    return wd.SIMPLE.pack(code, 0, 0)


class WatchdogTest(unittest.TestCase):
    def setUp(self):
        self.ctl = Controller()
        self.dog = wd.Watchdog(("127.0.0.1", 0), self.ctl.address, timeout_s=0.2, limits=(0.6, 0.3, 1.0), client_hold_s=0.5, insecure=True)
        self.running = True
        self.thread = threading.Thread(target=self.dog.serve, args=(lambda: self.running,), daemon=True)
        self.thread.start()
        self.me = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.me.bind(("127.0.0.1", 0))
        self.me.settimeout(0.5)

    def tearDown(self):
        self.running = False
        self.thread.join(1)
        self.dog.close()
        self.me.close()
        self.ctl.sock.close()

    def send(self, *frames, sock=None):
        for f in frames:
            (sock or self.me).sendto(f, self.dog.address)
        time.sleep(0.05)

    def test_passes_known_commands_and_acks(self):
        frames = [simple(wd.HEARTBEAT), simple(wd.AUTO_MODE), vel(wd.VX, 0.15), vel(wd.VY, 0.0), vel(wd.YAW, -0.0)]
        self.send(*frames)
        self.assertEqual(self.ctl.drain(), frames)
        magic, version, moving, _, count = wd.ACK.unpack(self.me.recv(64))
        self.assertEqual((magic, version), (b"MBWD", 1))
        self.assertEqual(count, 1)

    def test_ping_is_acked_not_passed_on(self):
        self.send(wd.PING)
        self.assertEqual(self.ctl.drain(), [])
        self.assertEqual(wd.ACK.unpack(self.me.recv(64))[0], b"MBWD")

    def test_drops_unknown_and_bad(self):
        self.send(simple(0x21010D06), struct.pack("<iiid", 999, 8, 1, 1.0), vel(wd.VX, float("nan")), b"junk")
        self.assertEqual(self.ctl.drain(), [])
        self.assertEqual(self.dog.dropped, 4)

    def test_clamps_speed(self):
        self.send(vel(wd.VX, 5.0), vel(wd.YAW, -9.0))
        self.assertEqual(self.ctl.drain(), [vel(wd.VX, 0.6), vel(wd.YAW, -1.0)])

    def test_silence_while_walking_stops_the_robot(self):
        self.send(vel(wd.VX, 0.15), vel(wd.VY, 0.0), vel(wd.YAW, 0.0))
        self.ctl.drain()
        time.sleep(0.4)  # longer than the 0.2 s timeout
        self.assertEqual(self.ctl.drain(), wd.stop_frames())
        self.assertFalse(self.dog.moving)
        time.sleep(0.4)
        self.assertEqual(self.ctl.drain(), [], "one stop, not a stream of them")

    def test_pings_alone_do_not_hold_a_walk(self):
        # medbot pings whenever it thinks the robot stands. If its stop was lost, the robot still walks:
        # the pings must not keep the watchdog from stopping it.
        self.send(vel(wd.VX, 0.15), vel(wd.VY, 0.0), vel(wd.YAW, 0.0))
        self.ctl.drain()
        for _ in range(8):  # 0.4 s of pings, longer than the 0.2 s timeout
            self.send(wd.PING)
        self.assertEqual(self.ctl.drain(), wd.stop_frames())
        self.assertFalse(self.dog.moving)

    def test_junk_from_the_client_does_not_hold_a_walk(self):
        self.send(vel(wd.VX, 0.15))
        self.ctl.drain()
        for _ in range(8):
            self.send(b"junk")
        self.assertEqual(self.ctl.drain(), wd.stop_frames())

    def test_stand_sit_is_dropped_while_walking(self):
        self.send(vel(wd.VX, 0.15), simple(wd.STAND_SIT))
        self.assertEqual(self.ctl.drain(), [vel(wd.VX, 0.15)])
        self.assertEqual(self.dog.dropped, 1)

    def test_stand_sit_passes_while_standing(self):
        self.send(simple(wd.STAND_SIT))
        self.assertEqual(self.ctl.drain(), [simple(wd.STAND_SIT)])

    def test_silence_while_standing_sends_nothing(self):
        self.send(wd.PING)
        time.sleep(0.4)
        self.assertEqual(self.ctl.drain(), [])

    def test_never_sends_stand_sit_by_itself(self):
        self.send(vel(wd.VX, 0.15))
        time.sleep(0.4)
        self.assertNotIn(simple(wd.STAND_SIT), self.ctl.drain())

    def test_second_client_is_ignored_while_first_is_active(self):
        other = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        other.bind(("127.0.0.1", 0))
        try:
            self.send(wd.PING)
            self.send(vel(wd.VX, 0.6), sock=other)
            self.assertEqual(self.ctl.drain(), [])
            time.sleep(0.6)  # the first client has been silent past client_hold_s
            self.send(vel(wd.VX, 0.1), sock=other)
            self.assertEqual(self.ctl.drain(), [vel(wd.VX, 0.1)])
        finally:
            other.close()


# --- with a fake clock and a fake socket: no waiting, no network ---------------------

CLIENT, CONTROLLER = ("10.0.0.2", 5000), ("10.0.0.9", 43893)


class FakeSock:
    def __init__(self):
        self.sent = []  # (frame, address)

    def sendto(self, frame, address):
        self.sent.append((frame, address))

    def getsockname(self):
        return ("127.0.0.1", 43990)

    def close(self):
        pass


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def triples(frames):
    """The (vx, vy, yaw) of each velocity set among these frames."""
    v = [wd.VELOCITY.unpack(f)[3] for f in frames if len(f) == wd.VELOCITY.size]
    return list(zip(v[0::3], v[1::3], v[2::3]))


# The walk back before 2026-11-28's run on Cerber: at 0.3 m/s, in one go, the record as it was asked.
# The tests written for it run on these options, to show they still work on the command line.
LEGACY = {"back_mps": 0.3, "back_yaw": 1.0, "back_gain": 1.0, "ramp_s": 0.0, "fresh_s": float("inf"), "leg_m": 0.0, "insecure": True}


class Rig(unittest.TestCase):
    options = dict(walk_back=True, pause_s=1.0, **LEGACY)  # 1 s here keeps the timings below short; the default is 2 s

    def setUp(self):
        self.sock, self.clock = FakeSock(), Clock()
        self.dog = wd.Watchdog(None, CONTROLLER, clock=self.clock, sock=self.sock, **self.options)

    def step(self, *frames, sender=CLIENT):
        """0.1 s: these datagrams arrive, then time passes."""
        for f in frames:
            self.dog.on_datagram(f, sender)
        for _ in range(5):
            self.clock.t += 0.02
            self.dog.tick()

    def walk(self, seconds, vx=0.0, vy=0.0, yaw=0.0):
        for _ in range(int(round(seconds * 10))):
            self.step(vel(wd.VX, vx), vel(wd.VY, vy), vel(wd.YAW, yaw))

    def silence(self, seconds):
        for _ in range(int(round(seconds * 10))):
            self.step()

    def pings(self, n, sender=CLIENT):
        for _ in range(n):
            self.step(wd.PING, sender=sender)

    def out(self):
        """What reached the controller since the last call."""
        got = [f for f, a in self.sock.sent if a == CONTROLLER]
        self.sock.sent = []
        return got


class RecordTest(Rig):
    def test_records_movement_only(self):
        self.walk(1.0, vx=0.2)
        self.walk(1.0)  # zeros: standing still
        self.assertEqual(list(self.dog.record), [(0.2, 0.0, 0.0)] * 10)

    def test_a_rest_with_the_link_up_starts_a_new_record(self):
        # Where the robot stood and heard the laptop, the link works: no way back past that point.
        # And in a long rest the robot may be turned or moved with the vendor's pad.
        self.walk(1.0, vx=0.2)
        self.walk(0.1)  # zeros: it stands
        self.pings(60)  # 6 s
        self.walk(1.0, yaw=0.3)
        self.assertEqual(list(self.dog.record), [(0.0, 0.0, 0.3)] * 10)

    def test_a_short_rest_or_a_silent_one_keeps_the_record(self):
        self.walk(1.0, vx=0.2)
        self.walk(0.1)
        self.pings(30)  # 3 s: shorter than the rest
        self.walk(1.0, yaw=0.3)
        self.walk(0.1)
        self.silence(6.0)  # long, but the laptop is not heard: nothing says the link works here
        self.walk(1.0, vx=0.1)
        self.assertEqual(len(self.dog.record), 30)

    def test_keeps_the_last_10_s(self):
        self.walk(3.0, vx=0.1)
        self.walk(10.0, vx=0.2)
        self.assertEqual(list(self.dog.record), [(0.2, 0.0, 0.0)] * 100)


class OffByDefaultTest(Rig):
    options = dict(LEGACY)

    def test_without_walk_back_it_only_stops(self):
        self.walk(1.0, vx=0.2)
        self.out()
        self.silence(5.0)
        self.assertEqual(self.out(), wd.stop_frames())


class WalkBackTest(Rig):
    def lose_the_link(self):
        self.walk(1.0, vx=0.2)
        self.walk(1.0, yaw=0.3)
        self.out()
        self.silence(0.6)

    def test_walks_back_the_way_it_came_then_waits(self):
        self.lose_the_link()
        self.assertEqual(self.out(), wd.stop_frames())
        self.assertEqual(self.dog.state, wd.BACK)
        self.silence(0.7)  # still inside the 1.0 s pause
        self.assertEqual(self.out(), [])
        self.silence(4.0)
        got = self.out()
        back = triples(got[:-len(wd.stop_frames())])
        self.assertEqual(back[-10:], [(-0.2, 0.0, 0.0)] * 10)
        self.assertEqual(set(back[:-10]), {(0.0, 0.0, -0.3)})
        self.assertIn(len(back[:-10]), (14, 15))  # 1.0 s driven + the 0.5 s before the stop
        self.assertEqual(got[-len(wd.stop_frames()):], wd.stop_frames())
        self.assertIn(simple(wd.AUTO_MODE), got)
        self.assertNotIn(simple(wd.STAND_SIT), got)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.silence(3.0)
        self.assertEqual(self.out(), [], "one walk back for one link loss")

    def test_a_fast_walk_is_walked_back_at_own_speed_the_same_distance(self):
        self.walk(1.0, vx=0.6, yaw=0.4)  # a live client may drive at 0.6 m/s
        self.assertEqual(triples(self.out())[-1], (0.6, 0.0, 0.4))
        self.silence(0.6)  # lost
        self.silence(8.0)
        back = [t for t in triples(self.out()) if t != (0.0, 0.0, 0.0)]
        self.assertTrue(all(abs(vx) <= wd.OWN_MPS and abs(vy) <= wd.OWN_MPS for vx, vy, _ in back))
        self.assertEqual(set(back), {(-0.3, 0.0, -0.2)})
        self.assertIn(len(back), (28, 30))  # twice the 14 or 15 steps of a walk back at the speed driven
        self.assertEqual(self.dog.state, wd.WAIT)

    def test_a_slow_tick_does_not_stretch_the_walk_back(self):
        # Seen end to end on a laptop: with ticks 20-30 ms apart each step of the walk back lasted
        # 0.118 s, not 0.1 s, and the robot turned -100 deg back after +87 deg out.
        self.walk(1.0, yaw=0.3)
        self.silence(0.6)  # lost: the stop
        steps = len(self.dog.record)
        sent, send = [], self.sock.sendto
        self.sock.sendto = lambda frame, to: (sent.append((self.clock.t, frame)), send(frame, to))
        for _ in range(300):  # a busy computer: the watchdog ticks every 30 ms
            self.clock.t += 0.03
            self.dog.tick()
        yaws = [(t, wd.VELOCITY.unpack(f)[3]) for t, f in sent if len(f) == wd.VELOCITY.size and wd.VELOCITY.unpack(f)[0] == wd.YAW]
        turned = sum(w * (t1 - t0) for (t0, w), (t1, _) in zip(yaws, yaws[1:]))
        self.assertAlmostEqual(turned, -0.3 * wd.RECORD_STEP_S * steps, delta=0.3 * wd.RECORD_STEP_S)  # within one step
        self.assertEqual(self.dog.state, wd.WAIT)

    def test_a_hiccup_in_the_pause_goes_on_driving(self):
        self.lose_the_link()
        self.out()
        self.pings(3)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.silence(3.0)
        self.assertEqual(self.out(), [])

    def test_link_back_ends_the_walk_back_at_once(self):
        self.lose_the_link()
        self.silence(1.5)
        self.out()
        self.pings(3)
        self.assertEqual(self.out()[-len(wd.stop_frames()):], wd.stop_frames())
        self.assertEqual(self.dog.state, wd.WAIT)

    def test_one_datagram_is_not_the_link(self):
        self.lose_the_link()
        self.silence(1.5)
        self.pings(1)
        self.assertEqual(self.dog.state, wd.BACK)

    def test_a_held_key_does_nothing_until_the_answer(self):
        self.lose_the_link()
        self.silence(1.5)
        self.pings(3)
        self.out()
        self.walk(1.0, vx=0.2)  # the person still holds W
        self.assertEqual(wd.ACK.unpack(self.sock.sent[-1][0])[3], wd.WAIT)  # the last ack says so
        self.assertEqual(self.out(), [])
        self.step(wd.RESUME)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.walk(0.1, vx=0.2)
        self.assertEqual(triples(self.out()), [(0.2, 0.0, 0.0)])

    def test_another_laptop_can_bring_the_link_back(self):
        self.lose_the_link()
        self.silence(2.5)  # the first client has been silent past client_hold_s
        self.pings(3, sender=("10.0.0.3", 6000))
        self.assertEqual(self.dog.state, wd.WAIT)
        self.assertEqual(self.dog.client, ("10.0.0.3", 6000))


def ground(steps):
    """m of ground and rad of turn in a run of recorded steps."""
    return (sum(math.hypot(vx, vy) for vx, vy, _ in steps) * wd.RECORD_STEP_S,
            sum(yaw for _, _, yaw in steps) * wd.RECORD_STEP_S)


def move(pose, vx, vy, yaw, dt):
    """A pose after dt at these speeds in the robot's frame (yaw as heading rate)."""
    x, y, h = pose
    mid = h + yaw * dt / 2
    return (x + (vx * math.cos(mid) - vy * math.sin(mid)) * dt, y + (vx * math.sin(mid) + vy * math.cos(mid)) * dt, h + yaw * dt)


class TimedRig(Rig):
    """Keeps the time of every frame to the controller, to integrate what the robot was asked."""

    def setUp(self):
        super().setUp()
        self.timed, send = [], self.sock.sendto
        self.sock.sendto = lambda frame, to: (self.timed.append((self.clock.t, frame)) if to == CONTROLLER else None, send(frame, to))

    def asked(self, since=0.0):
        """(t, vx, vy, yaw) each time the velocity changed, since this time."""
        out, axes = [], {wd.VX: 0.0, wd.VY: 0.0, wd.YAW: 0.0}
        for when, f in self.timed:
            if when >= since and len(f) == wd.VELOCITY.size:
                code, _, _, value = wd.VELOCITY.unpack(f)
                axes[code] = value
                if code == wd.YAW:
                    out.append((when, axes[wd.VX], axes[wd.VY], axes[wd.YAW]))
        return out

    def walked_back(self, since, gain=wd.BACK_GAIN):
        """Ground, turn and top ground speed of what the robot was asked since this time, for a
        robot that walks gain times as far backwards."""
        rows, dist, turn, top = self.asked(since), 0.0, 0.0, 0.0
        for (t0, vx, vy, yaw), (t1, _, _, _) in zip(rows, rows[1:] + [(self.clock.t, 0, 0, 0)]):
            vx = vx * gain if vx < 0 else vx
            dist += math.hypot(vx, vy) * (t1 - t0)
            turn += yaw * (t1 - t0)
            top = max(top, math.hypot(vx, vy))
        return dist, turn, top

    def acked_state(self):
        """The state the next ack carries (a datagram to read it would count for the link)."""
        return self.dog._ack_state()

    def run_until(self, done, seconds):
        for _ in range(int(seconds * 10)):
            if done():
                return True
            self.silence(0.1)
        return done()


class HonestRecordTest(TimedRig):
    """The record holds what the robot can have walked, not what it was asked (seen on Cerber,
    2026-11-28: the record held 3.0 m, the robot had walked 2.47 m)."""

    options = {"walk_back": True, "pause_s": 1.0, "insecure": True}

    def test_a_start_from_standing_is_not_full_speed(self):
        self.walk(3.0, vx=0.3)
        dist, _ = ground(self.dog.record)
        self.assertLess(dist, 0.9 - 0.3 * wd.RAMP_S * 0.7)
        self.assertGreater(dist, 0.9 - 0.3 * wd.RAMP_S * 1.5)

    def test_a_short_stop_costs_a_restart(self):
        self.walk(1.0, vx=0.3)
        self.walk(0.3)  # medbot's own stop (its dead-man), then the key again
        self.walk(1.0, vx=0.3)
        dist, _ = ground(self.dog.record)
        self.assertLess(dist, 0.6 - 0.3 * wd.RAMP_S)  # each start from standing costs about speed * RAMP_S

    def test_silence_before_the_watchdogs_stop_is_not_walking(self):
        # The stutters over Tailscale: velocities stop coming, the watchdog stops the robot after
        # 0.5 s, the link heals in the pause and driving goes on. The 0.5 s held what was asked.
        self.walk(1.0, vx=0.3)
        self.silence(0.6)
        self.pings(3)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.walk(1.0, vx=0.3)
        dist, _ = ground(self.dog.record)
        self.assertLess(dist, 0.3 * (2.0 + wd.FRESH_S) - 0.3 * wd.RAMP_S)

    def test_backwards_the_record_holds_the_gain(self):
        self.walk(3.0, vx=-0.2)
        dist, _ = ground(self.dog.record)
        self.assertGreater(dist, 0.6 * 1.05)  # more than asked, even with the start from standing

    def test_a_look_goes_into_the_record_from_standing(self):
        self.walk(1.0, vx=0.2)
        self.silence(2.0)
        self.pings(3)  # WAIT
        self.dog.record.clear()
        self.step(probe(vx=0.2, seconds=2.0))
        self.pings(19)  # the link holds: only the look's own record
        self.assertLess(ground(self.dog.record)[0], 0.4 - 0.2 * wd.RAMP_S * 0.7)


class SlowBackTest(TimedRig):
    options = {"walk_back": True, "pause_s": 1.0, "leg_m": 0.0, "insecure": True}  # one leg: the pace and the path

    def test_the_same_path_slower(self):
        self.walk(2.0, vx=0.3)
        self.walk(2.0, vx=0.3, yaw=0.4)  # a curve
        self.out()
        self.silence(0.6)
        record = list(self.dog.record)
        lost = self.clock.t
        self.assertTrue(self.run_until(lambda: self.dog.state == wd.WAIT, 30))
        dist, turn, top = self.walked_back(lost)
        out_dist, out_turn = ground(record)
        self.assertLessEqual(top, wd.BACK_MPS + 1e-9)
        self.assertAlmostEqual(turn, -out_turn, delta=0.01)
        self.assertAlmostEqual(dist, out_dist, delta=0.01)  # with the gain it is asked, the same ground
        self.assertGreater(self.clock.t - lost, 1.0 + out_dist / wd.BACK_MPS)  # slower than the record's 4 s
        # The same path: from where the record ends, the walk back ends where the record starts.
        pose = (0.0, 0.0, 0.0)
        for vx, vy, yaw in record:
            pose = move(pose, vx, vy, yaw, wd.RECORD_STEP_S)
        self.assertGreater(math.hypot(pose[0], pose[1]), 1.0)
        rows = self.asked(lost)
        for (t0, vx, vy, yaw), (t1, _, _, _) in zip(rows, rows[1:] + [(self.clock.t, 0, 0, 0)]):
            pose = move(pose, vx * wd.BACK_GAIN if vx < 0 else vx, vy, yaw, t1 - t0)
        self.assertLess(math.hypot(pose[0], pose[1]), 0.02)
        self.assertLess(abs(pose[2]), 0.01)

    def test_backwards_it_is_asked_less(self):
        self.walk(2.0, vx=0.3)
        self.silence(0.6)
        lost = self.clock.t
        self.run_until(lambda: self.dog.state == wd.WAIT, 30)
        vxs = {round(vx, 4) for _, vx, _, _ in self.asked(lost) if vx < 0}
        self.assertIn(round(-wd.BACK_MPS / wd.BACK_GAIN, 4), vxs)


class LegsTest(TimedRig):
    options = {"walk_back": True, "pause_s": 1.0, "insecure": True}

    def lose(self, seconds=10.0):
        self.walk(seconds, vx=0.3)
        self.out()
        self.silence(0.6)
        self.record_m = ground(self.dog.record)[0]
        self.lost = self.clock.t

    def test_legs_with_a_listen_between(self):
        self.lose()
        self.assertGreater(self.record_m, 2.0)  # three legs
        states, legs = [], []
        while self.dog.state != wd.WAIT and self.clock.t - self.lost < 120:
            self.silence(0.1)
            s = self.acked_state()
            if not states or states[-1] != s:
                states.append(s)
        self.assertEqual(self.dog.state, wd.WAIT)
        b, l = wd.BACK, wd.LISTEN
        self.assertEqual(states, [b, b | 1 << 8, l | 1 << 8, b | 2 << 8, l | 2 << 8, b | 3 << 8, wd.WAIT])
        dist, _, top = self.walked_back(self.lost)
        self.assertAlmostEqual(dist, self.record_m, delta=0.01)
        self.assertLessEqual(top, wd.BACK_MPS + 1e-9)
        # Each listen: the robot stands, nothing is sent, for LISTEN_S.
        rows = self.asked(self.lost)
        rests = [t1 - t0 for (t0, vx, vy, yaw), (t1, _, _, _) in zip(rows, rows[1:]) if (vx, vy, yaw) == (0, 0, 0)]
        self.assertEqual(len([r for r in rests if r > 1.0]), 2)
        self.assertTrue(all(abs(r - wd.LISTEN_S) < 0.15 for r in rests if r > 1.0))

    def test_each_leg_is_one_metre(self):
        self.lose()
        self.run_until(lambda: self.dog.state == wd.LISTEN, 20)
        dist, _, _ = self.walked_back(self.lost)
        self.assertAlmostEqual(dist, wd.LEG_M, delta=0.01)

    def test_link_back_in_a_listen(self):
        self.lose()
        self.run_until(lambda: self.dog.state == wd.LISTEN, 20)
        self.silence(1.0)
        self.out()
        self.pings(3)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.assertEqual(self.out(), wd.stop_frames())
        self.silence(10.0)
        self.assertEqual(self.out(), [], "no second leg")

    def test_link_back_in_a_leg(self):
        self.lose()
        self.run_until(lambda: self.dog.state == wd.LISTEN, 20)
        self.run_until(lambda: self.dog.state == wd.BACK, 10)
        self.silence(1.0)  # in leg 2
        self.assertEqual(self.acked_state(), wd.BACK | 2 << 8)
        self.out()
        self.pings(3)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.assertEqual(self.out()[-len(wd.stop_frames()):], wd.stop_frames())
        self.assertEqual(self.acked_state(), wd.WAIT)

    def test_the_link_counts_across_a_leg_and_its_listen(self):
        self.lose()
        self.run_until(lambda: self.dog.state == wd.LISTEN, 20)
        self.dog.on_datagram(wd.PING, CLIENT)  # two datagrams just before the leg ended would count;
        self.dog.on_datagram(wd.PING, CLIENT)  # here: two at the start of the listen, then a third
        self.silence(0.5)
        self.pings(1)
        self.assertEqual(self.dog.state, wd.WAIT)

    def test_a_hiccup_in_the_pause_still_goes_on_driving(self):
        self.lose()
        self.pings(3)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.assertEqual(self.acked_state(), wd.DRIVE)

    def test_a_short_record_is_one_leg(self):
        self.lose(seconds=2.0)
        self.assertTrue(self.run_until(lambda: self.dog.state != wd.BACK and self.clock.t - self.lost > 1.5, 20))
        self.assertEqual(self.dog.state, wd.WAIT)


class CommandLineTest(unittest.TestCase):
    def test_the_old_options_still_work(self):
        a = wd.options(["--insecure-no-key", "--walk-back", "--record-s", "8", "--pause-ms", "1500", "--probe-max-s", "5", "--timeout-ms", "400"])
        self.assertTrue(a.walk_back)
        self.assertEqual((a.record_s, a.pause_ms, a.probe_max_s, a.timeout_ms), (8.0, 1500, 5.0, 400))
        self.assertEqual((a.back_mps, a.leg_m, a.listen_s, a.back_gain), (wd.BACK_MPS, wd.LEG_M, wd.LISTEN_S, wd.BACK_GAIN))

    def test_the_old_walk_back_by_options(self):
        a = wd.options(["--insecure-no-key", "--walk-back", "--back-mps", "0.3", "--back-yaw", "1", "--back-gain", "1", "--leg-m", "0", "--ramp-ms", "0", "--fresh-ms", "100000"])
        self.assertEqual((a.back_mps, a.leg_m, a.ramp_ms), (0.3, 0.0, 0))

    def test_bad_values_are_refused(self):
        for bad in (["--back-mps", "0"], ["--back-gain", "-1"], ["--leg-m", "-1"]):
            with self.assertRaises(SystemExit):
                wd.options(bad)


def probe(vx=0.0, vy=0.0, yaw=0.0, seconds=2.0):
    return wd.PROBE_CMD.pack(b"MBWDprob", vx, vy, yaw, seconds)


class ProbeTest(Rig):
    def wait_for_an_answer(self):
        self.walk(1.0, vx=0.2)
        self.silence(2.0)
        self.pings(3)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.out()

    def test_no_link_at_the_end_it_comes_back(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=2.0))
        self.silence(2.0)
        fwd = triples(self.out())
        self.assertEqual(set(fwd), {(0.2, 0.0, 0.0), (0.0, 0.0, 0.0)})  # the walk, then the stop
        looked = len([t for t in fwd if t != (0.0, 0.0, 0.0)])
        self.assertTrue(19 <= looked <= 21)
        self.silence(6.0)
        back = [t for t in triples(self.out()) if t != (0.0, 0.0, 0.0)]
        self.assertEqual(set(back), {(-0.2, 0.0, 0.0)})
        # A real robot walks less far backwards than forwards. So it does not stop where the
        # look started: it goes on back along the older record, until the link or the record's end.
        self.assertGreater(len(back), looked)
        self.assertEqual(len(self.dog.record), 0)
        self.assertEqual(self.dog.state, wd.WAIT)

    def test_finding_the_link_ends_it(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=5.0))
        self.silence(1.0)
        self.pings(3)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.assertEqual(self.out()[-len(wd.stop_frames()):], wd.stop_frames())

    def test_time_up_with_the_link_never_lost(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=1.0))
        self.pings(15)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.silence(3.0)
        self.assertEqual([t for t in triples(self.out()) if t[0] < 0], [], "no walk back")

    def test_the_person_takes_over(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=5.0))
        self.out()
        self.walk(0.1, yaw=0.3)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.assertEqual(triples(self.out())[-1], (0.0, 0.0, 0.3))

    def test_stand_sit_during_a_look_stops_it_and_is_not_passed_on(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=5.0))
        self.out()
        self.step(simple(wd.STAND_SIT))  # a toggle right after a walk could drop the robot
        self.assertEqual(self.out(), wd.stop_frames())
        self.assertEqual(self.dog.state, wd.DRIVE)

    def test_clamped(self):
        self.wait_for_an_answer()
        self.step(probe(vx=5.0, seconds=60.0))
        self.assertEqual(triples(self.out())[0], (wd.OWN_MPS, 0.0, 0.0))  # not the 0.6 a live client may send
        self.silence(11.0)
        self.assertNotEqual(self.dog.state, wd.PROBE)

    def test_a_fast_look_keeps_its_direction(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.6, vy=0.3, yaw=0.4, seconds=1.0))
        self.assertEqual(triples(self.out())[0], (0.3, 0.15, 0.2))

    def test_broken_or_out_of_place_is_dropped(self):
        self.step(probe(vx=0.2))  # in DRIVE
        self.assertEqual(self.out(), [])
        self.wait_for_an_answer()
        for bad in (probe(vx=float("nan")), probe(), probe(vx=0.2, seconds=0.0), probe(vx=0.2, seconds=-1.0)):
            self.step(bad)
        self.assertEqual(self.out(), [])
        self.assertEqual(self.dog.state, wd.WAIT)


# --- the phone link (--phone-link, docs/phone-robot-link.md) ---------------------------

PHONE_BRIDGE = ("192.0.2.5", 50000)  # the Jetson's bridge (a documentation address)


class FakePhoneSock(FakeSock):
    def getsockname(self):
        return ("127.0.0.1", wd.PHONE_PORT)


def phone(interview=wd.INTERVIEW_RUNNING, ahead=float("nan"), ahead_ms=wd.AGE_UNKNOWN, seq=0, magic=wd.PHONE_MAGIC, version=1):
    return wd.PHONE.pack(magic, version, interview, 0, 0, ahead, ahead_ms, 0xFFFFFFFF, seq)


def backwards(frames):
    return [t for t in triples(frames) if t[0] < 0]


def forwards(frames):
    return [t for t in triples(frames) if t[0] > 0]


class PhoneRig(TimedRig):
    """The phone bridge sends a datagram every 0.1 s, saying self.says (None: silent)."""

    options = {"walk_back": True, "pause_s": 1.0, "insecure": True}

    def setUp(self):
        self.phone_sock = FakePhoneSock()
        self.options = dict(self.options, phone_sock=self.phone_sock)
        super().setUp()
        self.says = None
        self.seq = 0

    def step(self, *frames, sender=CLIENT):
        if self.says is not None:
            self.seq += 1
            self.dog.on_phone(phone(seq=self.seq, **self.says), PHONE_BRIDGE)
        super().step(*frames, sender=sender)

    def lose(self, seconds=2.0, vx=0.3):
        self.walk(seconds, vx=vx)
        self.out()
        self.silence(0.6)  # the stop
        self.assertEqual(self.out(), wd.stop_frames())
        self.assertEqual(self.dog.state, wd.BACK)
        self.lost = self.clock.t


class HoldTest(PhoneRig):
    def test_the_stop_on_a_lost_link_comes_as_before(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.walk(2.0, vx=0.3)
        self.out()
        self.silence(0.6)
        self.assertEqual(self.out(), wd.stop_frames())

    def test_an_interview_holds_the_walk_back_until_it_ends(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose()
        self.silence(30.0)
        self.assertEqual(self.out(), [], "the robot stays")
        self.assertEqual(self.dog.state, wd.HOLD)
        self.assertEqual(self.acked_state(), wd.HOLD)  # leg 0: before the first leg
        self.says = {"interview": wd.INTERVIEW_ENDED}
        self.silence(0.5)
        self.assertEqual(self.dog.state, wd.WAIT, "then it waits for the person: no walk back after a hold")
        self.assertEqual(self.acked_state(), wd.WAIT)
        self.silence(60.0)
        self.assertEqual(self.out(), [], "never a walk back after a hold")

    def test_none_ends_the_hold_too(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose()
        self.silence(3.0)
        self.says = {"interview": wd.INTERVIEW_NONE}
        self.silence(0.5)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.silence(30.0)
        self.assertEqual(self.out(), [])

    def test_a_silent_phone_ends_the_hold_after_phone_silent_s(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose()
        self.silence(2.0)
        self.assertEqual(self.dog.state, wd.HOLD)
        self.says = None
        quiet_from = self.clock.t
        self.assertTrue(self.run_until(lambda: self.dog.state != wd.HOLD, 20))
        self.assertAlmostEqual(self.clock.t - quiet_from, wd.PHONE_SILENT_S, delta=0.25)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.silence(30.0)
        self.assertEqual(self.out(), [])

    def test_unknown_counts_as_silence(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose()
        self.silence(2.0)
        self.says = {"interview": wd.INTERVIEW_UNKNOWN}
        quiet_from = self.clock.t
        self.assertTrue(self.run_until(lambda: self.dog.state != wd.HOLD, 20))
        self.assertAlmostEqual(self.clock.t - quiet_from, wd.PHONE_SILENT_S, delta=0.25)

    def test_the_longest_hold(self):
        self.dog.interview_max_s = 5.0
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose(seconds=10.0)
        self.assertTrue(self.run_until(lambda: self.dog.state == wd.HOLD, 5))
        held_from = self.clock.t
        self.assertTrue(self.run_until(lambda: self.dog.state != wd.HOLD, 20))
        self.assertAlmostEqual(self.clock.t - held_from, 5.0, delta=0.25)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.silence(30.0)
        self.assertEqual(self.dog.state, wd.WAIT, "no second hold, no walk back")

    def test_running_heard_more_than_2_s_ago_holds_nothing(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.walk(1.0, vx=0.3)
        self.says = None  # silent from here: 1 s of walking, 0.5 s to the stop, 1 s of pause: 2.5 s
        self.walk(1.0, vx=0.3)
        self.silence(0.6)
        self.out()
        self.silence(3.0)
        self.assertTrue(backwards(self.out()))
        self.assertNotEqual(self.dog.state, wd.HOLD)

    def test_an_interview_that_starts_in_a_leg_ends_the_leg(self):
        self.lose(seconds=10.0)
        self.run_until(lambda: self.dog.leg == 1 and self.dog.moving, 5)
        self.silence(1.0)
        self.out()
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.silence(0.1)
        self.assertEqual(self.dog.state, wd.HOLD)
        self.assertEqual(self.out()[-len(wd.stop_frames()):], wd.stop_frames())
        self.assertEqual(self.acked_state(), wd.HOLD | 1 << 8)
        self.silence(10.0)
        self.assertEqual(self.out(), [])
        self.says = {"interview": wd.INTERVIEW_ENDED, "ahead": float("inf"), "ahead_ms": 10}
        self.silence(0.5)
        self.assertEqual((self.dog.state, self.dog.leg), (wd.WAIT, 0), "the rest of the walk back is not walked")
        self.assertEqual(self.acked_state(), wd.WAIT)
        self.silence(30.0)
        self.assertEqual(self.out(), [])

    def test_an_interview_at_the_end_of_a_listen_holds(self):
        self.lose(seconds=10.0)
        self.run_until(lambda: self.dog.state == wd.LISTEN, 20)
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.run_until(lambda: self.dog.state != wd.LISTEN, 10)
        self.assertEqual(self.dog.state, wd.HOLD)
        self.assertEqual(self.acked_state(), wd.HOLD | 1 << 8)

    def test_the_link_back_during_a_hold_the_robot_stays(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose()
        self.silence(2.0)
        self.out()
        self.pings(5)
        self.assertEqual(self.dog.state, wd.HOLD)
        self.assertTrue(self.dog.hold_link)
        self.walk(1.0, vx=0.3)  # a held key does nothing
        self.assertEqual(self.out(), [])
        self.says = {"interview": wd.INTERVIEW_ENDED}
        self.pings(2)
        self.assertEqual(self.dog.state, wd.WAIT, "the link works here: the person answers")
        self.assertEqual(self.out(), [])

    def test_the_person_can_drive_again_once_the_link_is_back(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose()
        self.silence(2.0)
        self.step(wd.RESUME)  # one datagram is not the link
        self.assertEqual(self.dog.state, wd.HOLD)
        self.pings(3)
        self.step(wd.RESUME)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.out()
        self.walk(0.1, vx=0.2)
        self.assertEqual(triples(self.out()), [(0.2, 0.0, 0.0)])

    def test_the_link_lost_again_in_the_hold_waits_at_its_end(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose()
        self.silence(2.0)
        self.pings(5)
        self.silence(3.0)  # lost again
        self.says = {"interview": wd.INTERVIEW_ENDED}
        self.silence(0.5)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.silence(30.0)
        self.assertEqual(self.out(), [])

    def test_after_a_hold_the_person_answers_as_after_a_walk_back(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose()
        self.silence(2.0)
        self.says = {"interview": wd.INTERVIEW_ENDED}
        self.silence(0.5)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.walk(1.0, vx=0.3)  # the link is back, a key is held: nothing moves
        self.assertEqual(self.out(), [])
        self.assertEqual(self.dog.state, wd.WAIT)
        self.step(wd.RESUME)
        self.assertEqual(self.dog.state, wd.DRIVE)

    def test_after_a_hold_the_phone_starts_nothing(self):
        self.says = {"interview": wd.INTERVIEW_RUNNING}
        self.lose(seconds=10.0, vx=-0.3)  # a walk back would go forward
        self.silence(2.0)
        self.says = {"interview": wd.INTERVIEW_ENDED, "ahead": float("inf"), "ahead_ms": 10}
        self.silence(1.0)
        for interview in (wd.INTERVIEW_NONE, wd.INTERVIEW_RUNNING, wd.INTERVIEW_UNKNOWN, wd.INTERVIEW_ENDED):
            self.says = {"interview": interview, "ahead": float("inf"), "ahead_ms": 10}
            self.silence(15.0)
        self.assertEqual(self.out(), [])
        self.assertEqual(self.dog.state, wd.WAIT)


class BlockTest(PhoneRig):
    def test_something_ahead_ends_a_leg_that_goes_forward(self):
        self.lose(seconds=10.0, vx=-0.3)  # it backed out: the walk back goes forward, where the phone looks
        self.run_until(lambda: self.dog.moving, 5)
        self.silence(0.5)
        self.assertTrue(forwards(self.out()))
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": 0.4, "ahead_ms": 80}
        self.silence(0.1)
        self.assertEqual(self.dog.state, wd.LISTEN)
        self.assertEqual(self.out()[-len(wd.stop_frames()):], wd.stop_frames())
        self.assertEqual(self.dog.blocks, 1)
        self.silence(wd.LISTEN_S * 2)
        self.assertEqual(self.out(), [], "still in the way: it listens once more")
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": float("inf"), "ahead_ms": 80}
        self.silence(wd.LISTEN_S + 0.5)
        self.assertTrue(forwards(self.out()), "clear: the next leg")
        self.assertEqual((self.dog.state, self.dog.leg), (wd.BACK, 2))

    def test_far_enough_changes_nothing(self):
        self.lose(seconds=10.0, vx=-0.3)
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": 0.7, "ahead_ms": 80}
        self.run_until(lambda: self.dog.state == wd.LISTEN, 20)
        self.assertAlmostEqual(self.walked_back(self.lost)[0], wd.LEG_M, delta=0.01)
        self.assertEqual(self.dog.blocks, 0)

    def test_stale_missing_or_silent_changes_nothing(self):
        for says in ({"ahead": 0.3, "ahead_ms": 900}, {"ahead": float("nan"), "ahead_ms": 50},
                     {"ahead": 0.3, "ahead_ms": wd.AGE_UNKNOWN}, None):
            with self.subTest(says=says):
                self.setUp()
                self.says = {"interview": wd.INTERVIEW_NONE, "ahead": 0.3, "ahead_ms": 50}
                self.walk(10.0, vx=-0.3)
                self.says = says and dict(says, interview=wd.INTERVIEW_NONE)
                self.out()
                self.silence(0.6)
                self.lost = self.clock.t
                self.run_until(lambda: self.dog.state == wd.LISTEN, 20)
                self.assertAlmostEqual(self.walked_back(self.lost)[0], wd.LEG_M, delta=0.01)
                self.assertEqual(self.dog.blocks, 0)

    def test_a_walk_back_that_goes_backwards_is_not_stopped_by_what_is_ahead(self):
        # The robot walked out forwards and walks back backwards: the phone looks the other way.
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": 0.2, "ahead_ms": 50}
        self.lose(seconds=10.0, vx=0.3)
        self.run_until(lambda: self.dog.state == wd.LISTEN, 20)
        self.assertAlmostEqual(self.walked_back(self.lost)[0], wd.LEG_M, delta=0.01)
        self.assertEqual(self.dog.blocks, 0)

    def test_a_look_forward_ends_at_something_ahead(self):
        self.walk(1.0, vx=0.2)
        self.silence(2.0)
        self.pings(3)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.step(probe(vx=0.2, seconds=5.0))
        self.pings(5)
        self.out()
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": 0.5, "ahead_ms": 50}
        self.pings(1)
        self.assertEqual(self.out()[-len(wd.stop_frames()):], wd.stop_frames())
        self.assertEqual(self.dog.state, wd.DRIVE, "the link was there: medbot drives")
        self.assertEqual(self.dog.blocks, 1)

    def test_a_look_forward_with_the_link_lost_walks_back_at_something_ahead(self):
        self.walk(1.0, vx=0.2)
        self.silence(2.0)
        self.pings(3)
        self.step(probe(vx=0.2, seconds=5.0))
        self.silence(1.0)  # the link goes in the look
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": 0.5, "ahead_ms": 50}
        self.silence(0.1)
        self.assertEqual((self.dog.state, self.dog.leg), (wd.BACK, 0))
        self.silence(3.0)
        self.assertTrue(backwards(self.out()))

    def test_a_look_backwards_is_not_stopped_by_what_is_ahead(self):
        self.walk(1.0, vx=0.2)
        self.silence(2.0)
        self.pings(3)
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": 0.2, "ahead_ms": 50}
        self.step(probe(vx=-0.2, seconds=2.0))
        self.pings(10)
        self.assertEqual(self.dog.state, wd.PROBE)
        self.assertEqual(self.dog.blocks, 0)


class PhoneNeverStartsTest(PhoneRig):
    """The phone can only hold or stop: it never starts a movement and never cancels a stop."""

    every = [{"interview": i, "ahead": a, "ahead_ms": 50} for i in range(4) for a in (0.1, 2.0, float("inf"), float("nan"))]

    def test_standing_in_drive_the_phone_sends_nothing(self):
        self.pings(3)
        self.out()
        for says in self.every:
            self.says = says
            self.silence(0.3)
        self.assertEqual(self.out(), [])
        self.assertEqual(self.dog.state, wd.DRIVE)

    def test_waiting_for_the_answer_the_phone_starts_nothing(self):
        self.walk(1.0, vx=0.2)
        self.silence(2.0)
        self.pings(3)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.out()
        for says in self.every:
            self.says = says
            self.silence(0.3)
        self.assertEqual(self.out(), [])
        self.assertEqual(self.dog.state, wd.WAIT)

    def test_after_a_lost_link_the_phone_does_not_shorten_the_pause(self):
        self.says = {"interview": wd.INTERVIEW_ENDED, "ahead": float("inf"), "ahead_ms": 50}
        self.lose()
        self.silence(0.3)  # inside the 1 s pause
        self.assertEqual(self.out(), [])

    def test_clear_after_a_block_does_not_cut_the_listen_short(self):
        self.lose(seconds=10.0, vx=-0.3)
        self.run_until(lambda: self.dog.moving, 5)
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": 0.3, "ahead_ms": 50}
        self.silence(0.1)
        self.assertEqual(self.dog.state, wd.LISTEN)
        self.out()
        self.says = {"interview": wd.INTERVIEW_NONE, "ahead": float("inf"), "ahead_ms": 50}
        self.silence(wd.LISTEN_S - 0.3)
        self.assertEqual(self.out(), [])

    def test_the_phones_datagrams_are_not_the_link(self):
        self.lose()
        self.silence(1.0)
        for i in range(30):  # from the client's own address, even
            self.dog.on_phone(phone(wd.INTERVIEW_NONE, seq=i), CLIENT)
        self.assertNotEqual(self.dog.state, wd.WAIT)
        self.assertEqual(self.dog.client, CLIENT)
        self.assertEqual(len(self.dog.arrivals), 0)

    def test_a_phone_datagram_on_medbots_port_is_dropped(self):
        self.pings(3)
        dropped = self.dog.dropped
        self.step(phone(wd.INTERVIEW_RUNNING))
        self.assertEqual(self.dog.dropped, dropped + 1)
        self.assertIsNone(self.dog.running_at)

    def test_broken_phone_datagrams_are_counted(self):
        for bad in (b"junk", phone(magic=b"MBWDxxxx"), phone(version=2), phone()[:-1]):
            self.dog.on_phone(bad, PHONE_BRIDGE)
        self.assertEqual((self.dog.phone_bad, self.dog.phone_count), (4, 0))

    def test_only_the_bridge_counts_with_phone_from(self):
        self.dog.phone_from = PHONE_BRIDGE[0]
        self.dog.on_phone(phone(), ("192.0.2.66", 1))
        self.assertIsNone(self.dog.running_at)
        self.dog.on_phone(phone(), PHONE_BRIDGE)
        self.assertIsNotNone(self.dog.running_at)

    def test_each_phone_datagram_is_answered_with_the_state(self):
        self.dog.on_phone(phone(), PHONE_BRIDGE)
        frame, to = self.phone_sock.sent[-1]
        self.assertEqual(to, PHONE_BRIDGE)
        self.assertEqual(wd.PHONE_ACK.unpack(frame), (b"MBWDpack", 1, wd.DRIVE, 1))


def robot_dog(*argv):
    """The watchdog as the robot starts it: the command line's defaults, with a test's clock and socket."""
    a = wd.options(["--insecure-no-key", "--controller", "%s:%d" % CONTROLLER, "--walk-back"] + list(argv))
    sock, clock = FakeSock(), Clock()
    return wd.build(a, clock=clock, sock=sock), sock, clock


class SafeDefaultsTest(unittest.TestCase):
    """The walk back is blind behind the robot: by default it remembers 4 s and waits 4 s."""

    def run_for(self, dog, clock, seconds, frames=(), every=0.1):
        next_at, end = clock.t, clock.t + seconds
        while clock.t < end - 1e-9:
            if frames and clock.t >= next_at - 1e-9:
                for f in frames:
                    dog.on_datagram(f, CLIENT)
                next_at += every
            clock.t += 0.01
            dog.tick()

    def full_stick(self, dog, clock, seconds):
        self.run_for(dog, clock, seconds, (vel(wd.VX, 5.0), vel(wd.VY, 0.0), vel(wd.YAW, 0.0)))  # clamped to 0.6 m/s
        return sum(math.hypot(vx, vy) for vx, vy, _ in dog.record) * wd.RECORD_STEP_S

    def test_the_defaults(self):
        a = wd.options(["--insecure-no-key", "--walk-back"])
        self.assertEqual((a.record_s, a.pause_ms), (4.0, 4000))
        dog, _, _ = robot_dog()
        self.assertEqual((dog.record.maxlen, dog.pause_s, dog.probe_max_s), (40, 4.0, 4.0))

    def test_full_stick_gives_at_most_2_4_m_to_walk_back(self):
        dog, sock, clock = robot_dog()
        self.assertAlmostEqual(self.full_stick(dog, clock, 4.0), 2.16, delta=0.01)  # from standing
        self.assertAlmostEqual(self.full_stick(dog, clock, 30.0), 2.4, delta=0.001)  # the most there is
        old, _, old_clock = robot_dog("--record-s", "10")
        self.assertAlmostEqual(self.full_stick(old, old_clock, 30.0), 6.0, delta=0.001)

    def gap_walks_back(self, gap, *argv):
        """Walking, then the relay is silent for gap seconds, then medbot pings every 50 ms."""
        dog, sock, clock = robot_dog(*argv)
        self.run_for(dog, clock, 3.0, (vel(wd.VX, 0.3), vel(wd.VY, 0.0), vel(wd.YAW, 0.0)))
        sock.sent = []
        self.run_for(dog, clock, gap)
        self.run_for(dog, clock, 3.0, (wd.PING,), every=0.05)
        return any(v[0] < 0 for v in triples([f for f, _ in sock.sent]))

    def test_a_relay_gap_under_4_3_s_starts_no_walk_back(self):
        self.assertFalse(self.gap_walks_back(4.2))
        self.assertTrue(self.gap_walks_back(4.35))
        self.assertFalse(self.gap_walks_back(2.2, "--pause-ms", "2000"))
        self.assertTrue(self.gap_walks_back(2.35, "--pause-ms", "2000"), "the old default")


class PhoneFromTest(unittest.TestCase):
    def options(self, phone_from):
        return wd.options(["--insecure-no-key", "--walk-back", "--phone-link", "127.0.0.1:0", "--phone-from", phone_from])

    def test_a_host_name_is_refused(self):
        for name in ("jetson", "jetson.local", "localhost", "192.0.2", "192.0.2.300", "::1"):
            with self.subTest(name=name):
                with open(os.devnull, "w") as quiet:
                    err, sys.stderr = sys.stderr, quiet
                    try:
                        with self.assertRaises(SystemExit):
                            self.options(name)
                    finally:
                        sys.stderr = err

    def test_an_address_is_taken_as_the_socket_writes_it(self):
        self.assertEqual(self.options("192.0.2.7").phone_from, "192.0.2.7")

    def test_datagrams_from_that_address_count_and_others_not(self):
        sock, phone_sock, clock = FakeSock(), FakePhoneSock(), Clock()
        dog = wd.build(self.options(PHONE_BRIDGE[0]), clock=clock, sock=sock, phone_sock=phone_sock)
        dog.on_phone(phone(seq=1, interview=wd.INTERVIEW_RUNNING), PHONE_BRIDGE)
        dog.on_phone(phone(seq=2, interview=wd.INTERVIEW_RUNNING), ("192.0.2.6", PHONE_BRIDGE[1]))
        self.assertEqual((dog.phone_count, dog.phone_bad), (1, 1))


class PhoneOffTest(unittest.TestCase):
    """Without --phone-link: no phone port, and the same frames as before, byte for byte."""

    def run_one(self, phone_sock):
        sock, clock = FakeSock(), Clock()
        dog = wd.Watchdog(None, CONTROLLER, clock=clock, sock=sock, walk_back=True, pause_s=1.0, phone_sock=phone_sock, insecure=True)

        def step(*frames):
            for f in frames:
                dog.on_datagram(f, CLIENT)
            for _ in range(5):
                clock.t += 0.02
                dog.tick()

        for _ in range(60):
            step(vel(wd.VX, -0.3), vel(wd.VY, 0.1), vel(wd.YAW, 0.2))
        for _ in range(250):
            step()
        for _ in range(3):
            step(wd.PING)
        step(probe(vx=0.2, seconds=2.0))
        for _ in range(100):
            step()
        return [(clock_frame, to) for clock_frame, to in sock.sent]

    def test_a_silent_phone_link_changes_no_byte(self):
        self.assertEqual(self.run_one(None), self.run_one(FakePhoneSock()))

    def test_off_by_default(self):
        dog = wd.Watchdog(None, CONTROLLER, clock=Clock(), sock=FakeSock(), walk_back=True, insecure=True)
        self.assertIsNone(dog.phone_sock)
        self.assertIsNone(wd.options(["--insecure-no-key", "--walk-back"]).phone_link)

    def test_phone_link_needs_walk_back(self):
        with self.assertRaises(SystemExit):
            wd.options(["--insecure-no-key", "--phone-link", "127.0.0.1:43991"])
        a = wd.options(["--insecure-no-key", "--walk-back", "--phone-link", "127.0.0.1:43991", "--phone-silent-s", "5", "--interview-max-s", "60", "--phone-stop-m", "0.5"])
        self.assertEqual((a.phone_link, a.phone_silent_s, a.interview_max_s, a.phone_stop_m), ("127.0.0.1:43991", 5.0, 60.0, 0.5))
        with self.assertRaises(SystemExit):
            wd.options(["--insecure-no-key", "--walk-back", "--phone-link", "127.0.0.1:43991", "--phone-stop-m", "-1"])

    def test_the_phone_port_on_real_sockets(self):
        dog = wd.Watchdog(("127.0.0.1", 0), ("127.0.0.1", 9), walk_back=True, phone_listen=("127.0.0.1", 0), insecure=True)
        running = [True]
        thread = threading.Thread(target=dog.serve, args=(lambda: running[0],), daemon=True)
        thread.start()
        me = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        me.settimeout(1.0)
        try:
            me.sendto(phone(), dog.phone_sock.getsockname())
            self.assertEqual(wd.PHONE_ACK.unpack(me.recv(64))[0], wd.PHONE_ACK_MAGIC)
            self.assertEqual(dog.phone_count, 1)
            self.assertIsNone(dog.client, "the phone is not medbot")
        finally:
            running[0] = False
            thread.join(1)
            dog.close()
            me.close()


# --- a stop that does not go out (Aikido 1241658558) -----------------------------------


class FlakySock(FakeSock):
    """The controller's socket fails while down is True, or for the next fail_next sends."""

    def __init__(self):
        FakeSock.__init__(self)
        self.down = False
        self.fail_next = 0
        self.tried = []  # every frame tried towards the controller

    def sendto(self, frame, address):
        if address == CONTROLLER:
            self.tried.append(frame)
            if self.down or self.fail_next:
                self.fail_next = max(0, self.fail_next - 1)
                raise OSError("no route to the controller")
        FakeSock.sendto(self, frame, address)


class StopRetryTest(Rig):
    options = dict(LEGACY)

    def setUp(self):
        self.sock, self.clock = FlakySock(), Clock()
        self.dog = wd.Watchdog(None, CONTROLLER, clock=self.clock, sock=self.sock, **self.options)

    def acks(self):
        return [wd.ACK.unpack(f) for f, a in self.sock.sent if a == CLIENT]

    def test_a_failed_stop_stays_due_and_goes_out_later(self):
        self.walk(1.0, vx=0.2)
        self.out()
        self.sock.down = True
        self.silence(1.0)  # the timeout's stop fails, and so does each retry
        self.assertIsNotNone(self.dog.stop_due)
        self.assertTrue(self.dog.unsafe)
        self.assertFalse(self.dog.moving)  # the axes are cleared; unsafe is what counts
        self.assertGreater(self.sock.tried.count(wd.stop_frames()[-1]), 3, "the stop was tried again")
        self.sock.down = False
        self.silence(0.2)
        self.assertEqual(self.out(), wd.stop_frames(), "one whole stop once the controller is back")
        self.assertIsNone(self.dog.stop_due)
        self.silence(1.0)
        self.assertEqual(self.out(), [], "then no more stops")

    def test_a_partial_stop_sends_the_rest_and_then_all_of_it_again(self):
        self.walk(1.0, vx=0.2)
        self.out()
        self.sock.fail_next = 1  # only the first zero fails
        self.silence(0.6)
        self.assertEqual(self.out(), wd.stop_frames()[1:] + wd.stop_frames())

    def test_the_ack_says_moving_while_a_stop_is_due(self):
        self.walk(1.0, vx=0.2)
        self.sock.down = True
        self.silence(1.0)
        self.sock.sent = []
        self.step(wd.PING)
        self.assertEqual(self.acks()[-1][2], 1)

    def test_nothing_passes_while_a_stop_is_due(self):
        self.walk(1.0, vx=0.2)
        self.sock.down = True
        self.silence(1.0)
        dropped = self.dog.dropped
        self.dog.on_datagram(vel(wd.VX, 0.3), CLIENT)
        self.dog.on_datagram(simple(wd.STAND_SIT), CLIENT)
        self.assertEqual(self.dog.dropped, dropped + 2)
        self.assertFalse(self.dog.moving)
        self.assertNotIn(vel(wd.VX, 0.3), self.sock.tried)
        self.assertNotIn(simple(wd.STAND_SIT), self.sock.tried)
        self.sock.down = False  # the next frame sends the stop first, then passes
        self.out()
        self.dog.on_datagram(vel(wd.VX, 0.3), CLIENT)
        self.assertEqual(self.out(), wd.stop_frames() + [vel(wd.VX, 0.3)])

    def test_a_velocity_that_does_not_go_out_stops_the_robot(self):
        self.walk(1.0, vx=0.2)
        self.out()
        self.sock.fail_next = 1
        self.dog.on_datagram(vel(wd.VX, 0.0), CLIENT)  # medbot's stop, lost on the way to the controller
        self.assertEqual(self.out(), wd.stop_frames())
        self.assertIsNone(self.dog.stop_due)

    def test_no_walk_of_its_own_while_a_stop_is_due(self):
        self.sock, self.clock = FlakySock(), Clock()
        self.dog = wd.Watchdog(None, CONTROLLER, clock=self.clock, sock=self.sock, walk_back=True, pause_s=1.0, **LEGACY)
        self.walk(1.0, vx=0.2)
        self.sock.down = True
        self.silence(4.0)  # past the pause: the walk back would start
        moving = [f for f in self.sock.tried[-200:] if len(f) == wd.VELOCITY.size and wd.VELOCITY.unpack(f)[3] != 0.0]
        self.assertEqual(moving, [])


# --- only medbot's datagrams count (Aikido 1241658552) ---------------------------------

OTHER = ("10.0.0.3", 5000)


class LivenessTest(Rig):
    options = dict(LEGACY, client_hold_s=2.0)

    def test_junk_does_not_hold_the_clients_place(self):
        self.pings(1)
        for _ in range(30):  # 3 s of junk from the client
            self.step(b"junk")
        self.out()
        self.step(vel(wd.VX, 0.1), sender=OTHER)
        self.assertEqual(self.out(), [vel(wd.VX, 0.1)], "the client was silent: another laptop drives")

    def test_junk_does_not_make_a_client_and_gets_no_ack(self):
        self.step(b"junk", struct.pack("<iiid", 999, 8, 1, 1.0), vel(wd.VX, float("nan")))
        self.assertIsNone(self.dog.client)
        self.assertEqual([f for f, a in self.sock.sent if a == CLIENT], [])

    def test_known_frames_and_pings_are_acked(self):
        self.step(wd.PING, vel(wd.VX, 0.0))
        self.assertEqual(len([f for f, a in self.sock.sent if a == CLIENT]), 2)


# --- --allow-from (Aikido 1241658527) ---------------------------------------------------


class AllowFromTest(Rig):
    options = dict(LEGACY, allow_from=wd.networks("10.0.0.0/30, 192.0.2.9"))

    def test_others_are_refused_without_an_ack(self):
        self.step(vel(wd.VX, 0.1), sender=("192.0.2.5", 5000))
        self.assertEqual(self.sock.sent, [])
        self.assertIsNone(self.dog.client)
        self.assertEqual(self.dog.refused, 1)

    def test_allowed_senders_drive(self):
        self.step(vel(wd.VX, 0.1))
        self.step(vel(wd.VX, 0.2), sender=("192.0.2.9", 1))  # allowed, but the client holds its place
        self.assertEqual(self.out(), [vel(wd.VX, 0.1)])

    def test_options(self):
        self.assertIsNone(wd.options(["--insecure-no-key"]).allow_from)
        a = wd.options(["--insecure-no-key", "--allow-from", "192.168.5.100,100.64.0.0/10"])
        self.assertEqual([str(n) for n in a.allow_from], ["192.168.5.100/32", "100.64.0.0/10"])
        for bad in ("jetson", "192.0.2.300", ","):
            with self.subTest(bad=bad):
                with open(os.devnull, "w") as quiet:
                    err, sys.stderr = sys.stderr, quiet
                    try:
                        with self.assertRaises(SystemExit):
                            wd.options(["--insecure-no-key", "--allow-from", bad])
                    finally:
                        sys.stderr = err


# --- --key-file (Aikido 1241658527, 1241658544) -----------------------------------------

KEY = b"0123456789abcdef0123456789abcdef"


def seal(inner, boot, seq, key=KEY):
    body = wd.AUTH.pack(wd.AUTH_MAGIC, boot, seq) + inner
    return body + wd.mac(key, wd.TO_DOG, body)


class KeyTest(Rig):
    options = dict(LEGACY, key=KEY, insecure=False)

    def acks(self):
        got = [f for f, a in self.sock.sent if a == CLIENT]
        self.sock.sent = [(f, a) for f, a in self.sock.sent if a != CLIENT]
        return got

    def learn_boot(self):
        self.step(seal(wd.PING, wd.NO_BOOT, 1))
        ack = self.acks()[-1]
        body, tag = ack[:-wd.TAG_SIZE], ack[-wd.TAG_SIZE:]
        self.assertEqual(tag, wd.mac(KEY, wd.TO_MEDBOT, body))
        boot, echo = wd.AUTH_ACK.unpack(body[wd.ACK.size:])
        self.assertEqual(echo, 1)
        return boot

    def test_plain_frames_are_dropped_without_an_ack(self):
        self.step(vel(wd.VX, 0.1), wd.PING)
        self.assertEqual(self.sock.sent, [])
        self.assertEqual(self.dog.auth_bad, 2)
        self.assertIsNone(self.dog.client)

    def test_the_first_datagram_learns_the_nonce_and_drives_nothing(self):
        self.step(seal(vel(wd.VX, 0.1), wd.NO_BOOT, 1))
        self.assertEqual(len(self.acks()), 1, "answered, so medbot learns the nonce")
        self.assertEqual(self.out(), [])
        self.assertIsNone(self.dog.client)

    def test_sealed_frames_drive(self):
        boot = self.learn_boot()
        self.step(seal(vel(wd.VX, 0.1), boot, 2))
        self.assertEqual(self.out(), [vel(wd.VX, 0.1)])
        self.assertEqual(self.dog.client, CLIENT)

    def test_a_replay_or_an_old_counter_is_dropped(self):
        boot = self.learn_boot()
        frame = seal(vel(wd.VX, 0.1), boot, 5)
        self.step(frame)
        self.out()
        self.step(frame, seal(vel(wd.VX, 0.2), boot, 4))
        self.assertEqual(self.out(), [])
        self.assertEqual(self.dog.auth_bad, 2)

    def test_a_wrong_key_a_wrong_nonce_or_a_changed_byte_is_dropped(self):
        boot = self.learn_boot()
        self.acks()
        self.step(seal(vel(wd.VX, 0.1), boot, 2, key=b"another key, 32 bytes long......"))
        changed = bytearray(seal(vel(wd.VX, 0.1), boot, 3))
        changed[-wd.TAG_SIZE - 1] ^= 1
        self.step(bytes(changed))
        self.assertEqual(self.out(), [])
        self.assertEqual(self.dog.auth_bad, 2)
        self.step(seal(vel(wd.VX, 0.1), b"oldboot!", 4))  # made for an earlier run: answered, not obeyed
        self.assertEqual(len(self.acks()), 1)
        self.assertEqual(self.out(), [])

    def test_an_ack_cannot_pass_as_medbots_datagram(self):
        boot = self.learn_boot()
        self.step(seal(wd.PING, boot, 2))
        ack = self.acks()[-1]
        self.step(ack)  # reflected back to the watchdog
        self.assertEqual(self.acks(), [])

    def test_options(self):
        import tempfile
        self.assertIsNone(wd.options(["--insecure-no-key"]).key)
        with tempfile.TemporaryDirectory() as d:
            good, short = os.path.join(d, "good"), os.path.join(d, "short")
            with open(good, "wb") as f:
                f.write(KEY + b"\n")
            with open(short, "wb") as f:
                f.write(b"too short\n")
            self.assertEqual(wd.options(["--key-file", good]).key, KEY)
            for bad in (short, os.path.join(d, "missing")):
                with open(os.devnull, "w") as quiet:
                    err, sys.stderr = sys.stderr, quiet
                    try:
                        with self.assertRaises(SystemExit):
                            wd.options(["--key-file", bad])
                    finally:
                        sys.stderr = err

    def test_without_a_key_the_ack_is_as_before(self):
        dog = wd.Watchdog(None, CONTROLLER, clock=Clock(), sock=FakeSock(), insecure=True)
        dog.on_datagram(wd.PING, CLIENT)
        self.assertEqual(len(dog.sock.sent[-1][0]), wd.ACK.size)



class SecureByDefaultTest(unittest.TestCase):
    """Aikido 1241658527 and 1241658544: no key, no watchdog, unless --insecure-no-key says so."""

    def refused(self, argv):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            with self.assertRaises(SystemExit) as caught:
                wd.options(argv)
        self.assertEqual(caught.exception.code, 2)
        return out.getvalue()

    def test_the_command_line_refuses_to_start_without_a_key(self):
        said = self.refused([])
        self.assertIn("--key-file is required", said)
        self.assertIn("--insecure-no-key", said)
        self.refused(["--controller", "127.0.0.1:43893", "--allow-from", "192.168.5.100"])

    def test_a_key_and_insecure_together_are_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            good = os.path.join(d, "relay.key")
            with open(good, "wb") as f:
                f.write(KEY)
            self.assertIn("choose one", self.refused(["--key-file", good, "--insecure-no-key"]))
            a = wd.options(["--key-file", good, "--allow-from", "192.168.5.100", "--controller", "127.0.0.1:43893"])
            dog = wd.build(a, clock=Clock(), sock=FakeSock())
            self.assertEqual(dog.key, KEY)
            self.assertEqual([str(n) for n in dog.allow_from], ["192.168.5.100/32"])

    def test_insecure_is_said_on_the_command_line(self):
        a = wd.options(["--insecure-no-key"])
        self.assertIsNone(a.key)
        self.assertIsNone(wd.build(a, clock=Clock(), sock=FakeSock()).key)

    def test_the_class_needs_a_key_or_insecure(self):
        with self.assertRaises(ValueError):
            wd.Watchdog(None, CONTROLLER, clock=Clock(), sock=FakeSock())
        self.assertEqual(wd.Watchdog(None, CONTROLLER, clock=Clock(), sock=FakeSock(), key=KEY).key, KEY)

    def test_with_a_key_an_unsigned_datagram_gets_no_ack_and_moves_nothing(self):
        sock = FakeSock()
        dog = wd.Watchdog(None, CONTROLLER, clock=Clock(), sock=sock, key=KEY)
        for unsigned in (wd.PING, wd.VELOCITY.pack(wd.VX, 8, 1, 0.3), wd.SIMPLE.pack(wd.STAND_SIT, 0, 0)):
            dog.on_datagram(unsigned, CLIENT)
        self.assertEqual(sock.sent, [])
        self.assertEqual(dog.auth_bad, 3)


if __name__ == "__main__":
    unittest.main()
