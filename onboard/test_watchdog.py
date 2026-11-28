"""Tests for the watchdog. Standard library only, so they run on the robot's Python too:

    python3 -m unittest onboard/test_watchdog.py
"""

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
        self.dog = wd.Watchdog(("127.0.0.1", 0), self.ctl.address, timeout_s=0.2, limits=(0.6, 0.3, 1.0), client_hold_s=0.5)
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


class Rig(unittest.TestCase):
    options = {"walk_back": True, "pause_s": 1.0}  # 1 s here keeps the timings below short; the default is 2 s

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
    options = {}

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


if __name__ == "__main__":
    unittest.main()
