"""medbot and the watchdog with a shared key, and acks that are copies (Aikido 1241658527, 1241658544).

The real watchdog (onboard/medbot_watchdog.py) and the real Lite3Link over loopback UDP.
"""

from __future__ import annotations

import importlib.util
import socket
import threading
import time
from pathlib import Path

import pytest

from medbot import lite3
from medbot.lite3 import ACK, ACK_MAGIC, FullStick, Lite3Link, command

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("medbot_watchdog_auth", ROOT / "onboard" / "medbot_watchdog.py")
wd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wd)

KEY = b"0123456789abcdef0123456789abcdef"


def test_the_wire_constants_match_the_watchdogs():
    for name in ("AUTH", "AUTH_ACK"):
        assert getattr(lite3, name).format == getattr(wd, name).format
    for name in ("AUTH_MAGIC", "NO_BOOT", "TAG_SIZE", "KEY_MIN", "TO_DOG", "TO_MEDBOT"):
        assert getattr(lite3, name) == getattr(wd, name)
    assert lite3.mac(KEY, lite3.TO_DOG, b"x") == wd.mac(KEY, wd.TO_DOG, b"x")


@pytest.fixture
def relay():
    """A watchdog with a key on loopback, and a controller that records what reaches it."""
    controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    controller.bind(("127.0.0.1", 0))
    controller.settimeout(0.05)
    dog = wd.Watchdog(("127.0.0.1", 0), controller.getsockname(), timeout_s=0.5, key=KEY)
    running = [True]
    thread = threading.Thread(target=dog.serve, args=(lambda: running[0],), daemon=True)
    thread.start()
    yield dog, controller
    running[0] = False
    thread.join(1)
    dog.close()
    controller.close()


def drain(controller) -> list[bytes]:
    out = []
    while True:
        try:
            out.append(controller.recv(64))
        except TimeoutError:
            return out


def settle(link: Lite3Link, seconds: float = 0.2) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        link._read_acks()
        time.sleep(0.01)


def test_with_the_same_key_medbot_drives_through_the_watchdog(relay):
    dog, controller = relay
    link = Lite3Link("127.0.0.1", dog.address[1], FullStick(0.3, 0.15, 0.5), auto_mode=False, relay=True, key=KEY)
    assert link.signed
    assert link.ping()
    settle(link)
    assert link.heard, "the first ping learns the watchdog's nonce"
    assert link.send(1, 0, 0)
    settle(link)
    assert drain(controller) == command(0.3, 0.0, 0.0), "the controller gets the plain frames"
    assert link.heard and link.robot_moving


def test_with_another_key_nothing_passes_and_nothing_is_heard(relay):
    dog, controller = relay
    link = Lite3Link("127.0.0.1", dog.address[1], auto_mode=False, relay=True, key=b"another key, 32 bytes long......")
    for _ in range(3):
        link.ping()
        link.send(1, 0, 0)
    settle(link)
    assert not link.heard
    assert drain(controller) == []
    assert dog.auth_bad >= 6


def test_without_a_key_on_medbot_a_keyed_watchdog_drops_all(relay):
    dog, controller = relay
    link = Lite3Link("127.0.0.1", dog.address[1], auto_mode=False, relay=True, insecure=True)
    link.ping()
    link.send(1, 0, 0)
    settle(link)
    assert not link.heard and drain(controller) == []


def test_without_keys_the_bytes_are_as_before():
    controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    controller.bind(("127.0.0.1", 0))
    controller.settimeout(0.05)
    dog = wd.Watchdog(("127.0.0.1", 0), controller.getsockname(), timeout_s=0.5, insecure=True)
    running = [True]
    thread = threading.Thread(target=dog.serve, args=(lambda: running[0],), daemon=True)
    thread.start()
    try:
        link = Lite3Link("127.0.0.1", dog.address[1], FullStick(0.3, 0.15, 0.5), auto_mode=False, relay=True, insecure=True)
        assert not link.signed
        link.send(1, 0, 0)
        settle(link)
        assert link.heard
        assert drain(controller) == command(0.3, 0.0, 0.0)
    finally:
        running[0] = False
        thread.join(1)
        dog.close()
        controller.close()


def test_the_key_comes_from_the_environment(tmp_path, monkeypatch):
    path = tmp_path / "relay.key"
    path.write_bytes(KEY + b"\n")
    monkeypatch.setenv(lite3.RELAY_KEY_ENV, str(path))
    assert Lite3Link("127.0.0.1", 43990, relay=True, insecure=True).signed
    assert not Lite3Link("127.0.0.1", 43893, insecure=True).signed, "direct to the controller: no key"
    path.write_bytes(b"short\n")
    with pytest.raises(ValueError):
        Lite3Link("127.0.0.1", 43990, relay=True, insecure=True)


# --- acks that are copies -------------------------------------------------------------


class FakeWatchdog:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.5)
        self.port = self.sock.getsockname()[1]

    def receive(self) -> tuple[bytes, tuple]:
        return self.sock.recvfrom(256)


@pytest.fixture
def fake():
    f = FakeWatchdog()
    yield f
    f.sock.close()


def test_without_a_key_a_copied_ack_is_refused(fake):
    link = Lite3Link("127.0.0.1", fake.port, relay=True, insecure=True)
    link.ping()
    _, laptop = fake.receive()
    ack = ACK.pack(ACK_MAGIC, 1, 0, 0, 5)
    fake.sock.sendto(ack, laptop)
    settle(link, 0.1)
    assert link.heard
    link.acked_at = None
    link.ping()
    fake.receive()
    fake.sock.sendto(ack, laptop)  # the same ack again: a copy
    settle(link, 0.1)
    assert not link.heard and link.bad_acks == 1


def test_an_ack_from_another_port_is_refused(fake):
    link = Lite3Link("127.0.0.1", fake.port, relay=True, insecure=True)
    link.ping()
    _, laptop = fake.receive()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.sendto(ACK.pack(ACK_MAGIC, 1, 0, 0, 1), laptop)
        settle(link, 0.1)
    assert not link.heard


def sealed_ack(seq: int, boot: bytes = b"bootboot", key: bytes = KEY) -> bytes:
    body = ACK.pack(ACK_MAGIC, 1, 0, 0, 1) + lite3.AUTH_ACK.pack(boot, seq)
    return body + lite3.mac(key, lite3.TO_MEDBOT, body)


def test_with_a_key_only_a_fresh_answer_counts(fake):
    link = Lite3Link("127.0.0.1", fake.port, relay=True, key=KEY)
    link.ping()
    data, laptop = fake.receive()
    seq = lite3.AUTH.unpack(data[: lite3.AUTH.size])[2]
    fake.sock.sendto(sealed_ack(seq + 1), laptop)  # a counter we never sent
    fake.sock.sendto(sealed_ack(seq, key=b"another key, 32 bytes long......"), laptop)
    settle(link, 0.1)
    assert not link.heard and link.bad_acks == 2
    good = sealed_ack(seq)
    fake.sock.sendto(good, laptop)
    settle(link, 0.1)
    assert link.heard
    link.acked_at = None
    link.ping()
    fake.receive()
    fake.sock.sendto(good, laptop)  # replayed
    settle(link, 0.1)
    assert not link.heard and link.bad_acks == 3


def test_with_a_key_the_next_datagrams_carry_the_nonce(fake):
    link = Lite3Link("127.0.0.1", fake.port, relay=True, key=KEY)
    link.ping()
    data, laptop = fake.receive()
    assert lite3.AUTH.unpack(data[: lite3.AUTH.size])[1] == lite3.NO_BOOT
    fake.sock.sendto(sealed_ack(lite3.AUTH.unpack(data[: lite3.AUTH.size])[2]), laptop)
    settle(link, 0.1)
    link.ping()
    data, _ = fake.receive()
    magic, boot, _ = lite3.AUTH.unpack(data[: lite3.AUTH.size])
    assert (magic, boot) == (lite3.AUTH_MAGIC, b"bootboot")


# --- secure by default (Aikido 1241658527, 1241658544) ----------------------------------


def test_a_link_without_a_key_needs_insecure(monkeypatch):
    monkeypatch.delenv(lite3.RELAY_KEY_ENV, raising=False)
    with pytest.raises(ValueError, match="--relay-insecure"):
        Lite3Link("127.0.0.1", 43990, relay=True)
    with pytest.raises(ValueError, match="--direct-insecure"):
        Lite3Link("127.0.0.1", 43893)
    with pytest.raises(ValueError, match="takes no HMAC"):
        Lite3Link("127.0.0.1", 43893, key=KEY)
    assert Lite3Link("127.0.0.1", 43990, relay=True, key=KEY).insecure is False
    assert Lite3Link("127.0.0.1", 43990, relay=True, insecure=True).insecure is True


def test_with_a_key_an_unsigned_ack_is_never_taken(fake):
    link = Lite3Link("127.0.0.1", fake.port, relay=True, key=KEY)
    link.ping()
    _, laptop = fake.receive()
    for count in range(1, 4):
        fake.sock.sendto(ACK.pack(ACK_MAGIC, 1, 0, 0, count), laptop)  # the unsigned ack of a keyless watchdog
    settle(link, 0.1)
    assert not link.heard and link.bad_acks == 3


def options(**given):
    import argparse

    base = dict(relay=None, relay_key_file=None, relay_insecure=False, direct_insecure=False, host="192.168.2.1", cmd_port=43893,
                vx=0.6, vy=0.3, yaw=1.0, no_auto_mode=False, robot_net=None)  # fmt: skip
    return argparse.Namespace(**(base | given))


def test_medbot_with_relay_needs_the_key_or_relay_insecure(tmp_path):
    from medbot.__main__ import command_link

    key = tmp_path / "relay.key"
    key.write_bytes(KEY + b"\n")
    with pytest.raises(ValueError, match="--relay-key-file FILE or MEDBOT_RELAY_KEY_FILE"):
        command_link(options(relay="127.0.0.1:43990"), env={})
    by_flag = command_link(options(relay="127.0.0.1:43990", relay_key_file=str(key)), env={})
    by_env = command_link(options(relay="127.0.0.1:43990"), env={lite3.RELAY_KEY_ENV: str(key)})
    assert by_flag.signed and by_env.signed and not by_flag.insecure and by_flag.address == ("127.0.0.1", 43990)
    unsigned = command_link(options(relay="127.0.0.1:43990", relay_insecure=True), env={})
    assert unsigned.relay and not unsigned.signed and unsigned.insecure
    with pytest.raises(ValueError, match="choose one"):
        command_link(options(relay="127.0.0.1:43990", relay_insecure=True), env={lite3.RELAY_KEY_ENV: str(key)})
    with pytest.raises(ValueError, match="the relay key"):
        command_link(options(relay="127.0.0.1:43990", relay_key_file=str(tmp_path / "missing")), env={})


def test_medbot_direct_to_the_controller_needs_direct_insecure(tmp_path):
    from medbot.__main__ import command_link

    with pytest.raises(ValueError, match="--direct-insecure"):
        command_link(options(), env={})
    direct = command_link(options(direct_insecure=True), env={})
    assert not direct.relay and direct.insecure and direct.address == ("192.168.2.1", 43893)
    with pytest.raises(ValueError, match="need --relay"):
        command_link(options(relay_insecure=True), env={})
    with pytest.raises(ValueError, match="with --relay use the watchdog's key"):
        command_link(options(relay="127.0.0.1:43990", direct_insecure=True), env={})


@pytest.mark.parametrize("argv, says", [
    (["--relay", "127.0.0.1:43990"], "--relay needs the watchdog's shared key"),
    ([], "--direct-insecure"),
])
def test_the_medbot_command_refuses_to_start_without_a_key(argv, says, tmp_path):
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k != lite3.RELAY_KEY_ENV} | {"MEDBOT_DATA_DIR": str(tmp_path)}
    r = subprocess.run([sys.executable, "-m", "medbot", "--no-video", *argv], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and says in r.stderr
