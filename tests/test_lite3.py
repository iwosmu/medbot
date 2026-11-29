"""The bytes medbot sends, checked against robot-bridge's, which walked Cerber on 2026-11-26."""

import time

from medbot.lite3 import AUTO_MODE, HEARTBEAT, MANUAL_MODE, STAND_SIT, FullStick, Lite3Link, command, simple

# Dumped from robot-bridge's lite3.py (command, simple).
GOLDEN_CMD = "400100000800000001000000333333333333c33f450100000800000001000000333333333333b3bf410100000800000001000000000000000000d0bf"


def test_velocity_matches_robot_bridge():
    assert b"".join(command(0.15, -0.075, 0.25)).hex() == GOLDEN_CMD


def test_simple_frames_match_robot_bridge():
    assert simple(HEARTBEAT, 1).hex() == "010004210100000000000000"
    assert simple(AUTO_MODE).hex() == "030c01210000000000000000"
    assert simple(MANUAL_MODE).hex() == "020c01210000000000000000"
    assert simple(STAND_SIT).hex() == "020201210000000000000000"


class Recorder(Lite3Link):
    def __init__(self, **kw):
        super().__init__("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), insecure=True, **kw)
        self.sent: list[bytes] = []

    def _write(self, datagrams):
        self.sent += datagrams
        return True


def test_send_scales_sticks_and_wraps_in_auto_mode():
    link = Recorder(auto_mode=True)
    link.send(0.5, -0.5, 0.5)
    assert link.sent[0] == simple(HEARTBEAT, 1)
    assert link.sent[1] == simple(AUTO_MODE)
    assert link.sent[2:] == command(0.15, -0.075, 0.25)
    link.send(0.5, 0, 0)
    assert link.sent[5] == simple(HEARTBEAT, 2)  # the counter rises


def test_refuses_to_send_off_the_robots_network():
    # 192.0.2.0/24 is TEST-NET-1: this laptop never sends from it.
    link = Lite3Link("192.0.2.1", 43893, insecure=True)
    assert link.send(1, 0, 0) is False
    assert "not on the robot's network" in link.last_error


def test_loopback_robot_is_on_its_network():
    assert Lite3Link("127.0.0.1", 9, insecure=True).stop() is True


def test_stop_is_three_zeros_then_manual():
    link = Recorder(auto_mode=True)
    link.stop()
    assert link.sent == command(0.0, 0.0, 0.0) * 3 + [simple(MANUAL_MODE)]


def test_no_auto_mode_sends_velocities_only():
    link = Recorder(auto_mode=False)
    link.send(1, 0, 0)
    link.stop()
    assert link.sent == command(0.3, 0.0, 0.0) + command(0.0, 0.0, 0.0) * 3



# --- the round trip to the watchdog (round_trip), for the walk's stop distance --------------------------------


def _watchdog(delay_s):
    """Acks each datagram after delay_s, as the relay does (onboard/medbot_watchdog.py)."""
    import socket
    import threading

    from medbot.lite3 import ACK, ACK_MAGIC

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(0.2)
    stop = threading.Event()
    count = [0]

    def serve():
        while not stop.is_set():
            try:
                _, sender = s.recvfrom(256)
            except OSError:
                continue
            count[0] += 1
            time.sleep(delay_s)
            s.sendto(ACK.pack(ACK_MAGIC, 1, 0, 0, count[0]), sender)

    threading.Thread(target=serve, daemon=True).start()
    return s, stop


def _wait_acks(link, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        link._read_acks()
        time.sleep(0.005)


def test_the_round_trip_comes_from_clean_pings():
    s, stop = _watchdog(0.08)
    try:
        link = Lite3Link("127.0.0.1", s.getsockname()[1], relay=True, insecure=True)
        assert link.round_trip() is None  # nothing measured yet
        for _ in range(3):
            assert link.ping()
            _wait_acks(link, 0.15)
        rtt = link.round_trip()
        assert rtt is not None and 0.07 <= rtt < 0.15
    finally:
        stop.set()
        s.close()


def test_a_ping_after_a_command_still_in_flight_measures_nothing():
    """The first ack after the ping could be the command's: no synced clock, so such a ping is not counted."""
    s, stop = _watchdog(0.08)
    try:
        link = Lite3Link("127.0.0.1", s.getsockname()[1], relay=True, insecure=True)
        link.send(0.0, 0.0, 0.0)  # three datagrams, not acked yet
        link.ping()
        _wait_acks(link, 0.6)
        assert len(link._rtts) == 0
        link.ping()  # now all is acked: this one is clean
        _wait_acks(link, 0.15)
        assert len(link._rtts) == 1
    finally:
        stop.set()
        s.close()


def test_without_the_relay_there_is_no_round_trip():
    link = Lite3Link("127.0.0.1", 9, relay=False, insecure=True)
    assert link.ping() and link.round_trip() is None
