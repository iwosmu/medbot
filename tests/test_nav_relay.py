"""onboard/medbot_reports.py: the report relay for the robot's computer, on loopback."""

import importlib.util
import os
import socket
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("medbot_reports", ROOT / "onboard" / "medbot_reports.py")
mr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mr)


def udp(timeout=0.3) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(timeout)
    return s


def drain(s: socket.socket) -> list[bytes]:
    out = []
    while True:
        try:
            out.append(s.recv(4096))
        except (TimeoutError, ConnectionRefusedError):
            return out


def pump(relay, seconds=0.15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        relay.step(0.01)


def make(old, laptop=None, **kw):
    relay = mr.Relay(("127.0.0.1", 0), old.getsockname(), laptop, ("127.0.0.1", 0), **kw)
    return relay, relay.rx.getsockname()


def test_every_datagram_goes_to_both_unchanged_and_in_order():
    old, laptop, controller = udp(), udp(), udp()
    relay, listen = make(old, laptop.getsockname())
    frames = [os.urandom(n) for n in (220, 108, 60, 52, 1, 1400)] * 5
    for f in frames:
        controller.sendto(f, listen)
        pump(relay, 0.005)
    pump(relay)
    assert drain(old) == frames
    assert drain(laptop) == frames
    relay.close()


def test_the_old_target_gets_everything_when_the_laptop_is_gone():
    old, laptop, controller = udp(), udp(), udp()
    gone = laptop.getsockname()
    laptop.close()  # sends to it now fail with "connection refused" on loopback
    relay, listen = make(old, gone)
    frames = [bytes([i]) * 220 for i in range(200)]
    t0 = time.monotonic()
    for f in frames:
        controller.sendto(f, listen)
        relay.step(0.01)
    pump(relay)
    assert drain(old) == frames
    assert time.monotonic() - t0 < 2.0  # nothing waited for the laptop
    assert relay.failed_old == 0
    relay.close()


def test_the_laptop_is_served_when_the_old_target_is_gone():
    old, laptop, controller = udp(), udp(), udp()
    gone = old.getsockname()
    old.close()
    relay = mr.Relay(("127.0.0.1", 0), gone, laptop.getsockname(), None)
    frames = [bytes([i]) * 60 for i in range(50)]
    for f in frames:
        controller.sendto(f, relay.rx.getsockname())
        relay.step(0.01)
    pump(relay)
    assert drain(laptop) == frames
    relay.close()


def test_a_laptop_subscribes_and_is_forgotten_when_it_stops_asking():
    old, laptop, controller = udp(), udp(), udp()
    relay, listen = make(old, subscribe_timeout=0.3)
    sub = relay.sub.getsockname()
    controller.sendto(b"before", listen)
    pump(relay)
    assert drain(laptop) == []  # nobody asked yet
    laptop.sendto(b"give me the reports", sub)  # not the subscribe bytes
    pump(relay)
    controller.sendto(b"still nobody", listen)
    pump(relay)
    assert drain(laptop) == []
    laptop.sendto(mr.SUBSCRIBE, sub)
    pump(relay)
    controller.sendto(b"one", listen)
    pump(relay)
    assert drain(laptop) == [b"one"]
    time.sleep(0.35)  # the laptop stops asking
    controller.sendto(b"two", listen)
    pump(relay)
    assert drain(laptop) == []
    assert drain(old) == [b"before", b"still nobody", b"one", b"two"]
    relay.close()


def test_a_fixed_laptop_cannot_be_replaced_by_a_subscriber():
    old, laptop, stranger, controller = udp(), udp(), udp(), udp()
    relay, listen = make(old, laptop.getsockname())
    assert relay.sub is None  # no subscribe port at all
    controller.sendto(b"x", listen)
    pump(relay)
    assert drain(laptop) == [b"x"] and drain(stranger) == []
    relay.close()


def test_it_is_python_38_and_standard_library_only():
    import ast

    tree = ast.parse((ROOT / "onboard" / "medbot_reports.py").read_text(), feature_version=(3, 8))
    imported = {n.names[0].name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported <= {"argparse", "ipaddress", "select", "socket", "sys", "time"}
