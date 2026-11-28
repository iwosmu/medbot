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


if __name__ == "__main__":
    unittest.main()
