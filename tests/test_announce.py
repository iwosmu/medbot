"""medbot --announce: the Bonjour announcement the app looks for (medbot.announce)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
import uuid

import pytest

from medbot import announce as an


def test_the_command_for_each_system():
    have = lambda name: f"/usr/bin/{name}"  # noqa: E731
    assert an.command("medbot 47800", 47800, 47801, platform="darwin", which=have) == [
        "dns-sd", "-R", "medbot 47800", "_medbot-laptop._udp", "local", "47800", "scan=47801"]  # fmt: skip
    assert an.command("m", 47800, None, platform="linux", which=have) == ["avahi-publish", "-s", "m", "_medbot-laptop._udp", "47800"]
    assert an.command("m", 47800, 47801, platform="linux", which=lambda name: None) is None


@pytest.mark.parametrize("pose,scan", [(0, None), (65536, None), (47800, 0), (47800, 70000), (-1, 47801)])
def test_a_port_out_of_range_is_refused(pose, scan):
    with pytest.raises(ValueError):
        an.command("m", pose, scan, platform="darwin", which=lambda name: name)


def test_the_txt_says_the_cable_and_tailscale_addresses_when_there_are_some():
    have = lambda name: f"/usr/bin/{name}"  # noqa: E731
    assert an.command("m", 47850, 47851, cable=("169.254.10.20",), tail="100.100.1.2", platform="darwin", which=have) == [
        "dns-sd", "-R", "m", "_medbot-laptop._udp", "local", "47850",
        "scan=47851", "pose=47850", "cable=169.254.10.20", "tail=100.100.1.2"]  # fmt: skip


# The Mac's ifconfig on the night of the first floor scan (2026-11-28), its addresses
# replaced with documentation ones of the same kind; and Linux's ip -o.
IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
anpi0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet6 fe80::1%en0 prefixlen 64 secured scopeid 0xf
\tinet 192.168.1.10 netmask 0xfffffc00 broadcast 192.168.99.255
utun5: flags=8050<POINTOPOINT,RUNNING,MULTICAST> mtu 1400
\tinet 10.0.0.9 --> 10.0.0.9 netmask 0xffffffff
utun1: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.100.1.2 --> 100.100.1.2 netmask 0xffffffff
en12: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 169.254.10.20 netmask 0xffff0000 broadcast 169.254.255.255
"""
IP_O = """1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever
2: wlan0    inet 192.168.1.20/24 brd 192.168.1.255 scope global dynamic wlan0\\       valid_lft 3000sec
5: usb0    inet 172.20.10.3/28 brd 172.20.10.15 scope global usb0\\       valid_lft forever
"""


def test_the_laptops_cable_and_tailscale_addresses_are_read_from_its_interfaces():
    mac = an.interface_addresses(IFCONFIG)
    assert mac == [("lo0", "127.0.0.1"), ("en0", "192.168.1.10"), ("utun5", "10.0.0.9"), ("utun1", "100.100.1.2"), ("en12", "169.254.10.20")]
    assert an.facts(mac) == (("169.254.10.20",), "100.100.1.2")
    linux = an.interface_addresses(IP_O)
    assert linux == [("lo", "127.0.0.1"), ("wlan0", "192.168.1.20"), ("usb0", "172.20.10.3")]
    assert an.facts(linux) == (("172.20.10.3",), None)
    assert an.facts([("bridge100", "172.20.10.1")]) == ((), None)  # the phone's own hotspot address, not the laptop's


class FakeProc:
    started: list[list[str]] = []

    def __init__(self, cmd, **_):
        self.cmd, self.code = cmd, None
        FakeProc.started.append(cmd)

    def poll(self):
        return self.code

    def terminate(self):
        self.code = -15

    def wait(self, timeout=None):
        return self.code


def test_a_replug_gives_a_new_cable_address_and_the_announcement_is_renewed(monkeypatch):
    monkeypatch.setattr(an.subprocess, "Popen", FakeProc)
    FakeProc.started = []
    now = [[("en0", "192.168.1.20"), ("en12", "169.254.10.20")]]
    a = an.Announcer(47850, 47851, name="m", addresses=lambda: now[0], every=3600, platform="darwin", which=lambda name: name)
    assert a.start()
    try:
        assert FakeProc.started[-1][-2:] == ["pose=47850", "cable=169.254.10.20"]
        assert a.check() is False  # nothing changed: the same announcement goes on
        now[0] = [("en0", "192.168.1.20"), ("en12", "169.254.30.40")]  # the cable was plugged in again
        assert a.check() is True and a.renewed == 1
        assert FakeProc.started[-1][-1] == "cable=169.254.30.40" and a.running
        now[0] = [("en0", "192.168.1.20")]  # the cable pulled out
        assert a.check() is True and "pose=47850" not in FakeProc.started[-1]
    finally:
        a.close()
    assert not a.running and len(FakeProc.started) == 3


def test_no_responder_means_no_announcement_and_no_crash():
    a = an.Announcer(47800, None, platform="linux", which=lambda name: None)
    assert a.start() is False and not a.running
    a.close()


def test_the_service_type_is_the_one_the_app_may_look_for():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert f"<string>{an.SERVICE}</string>" in (root / "phone" / "Config" / "Info.plist").read_text()
    assert f'"{an.SERVICE}"' in (root / "phone" / "MedbotPhone" / "Wire" / "Wire.swift").read_text()


def test_announce_needs_the_pose_port():
    out = subprocess.run([sys.executable, "-m", "medbot", "--direct-insecure", "--announce", "--no-video"], capture_output=True, text=True, timeout=60)
    assert out.returncode == 2 and "--announce needs --phone-pose" in out.stderr


@pytest.mark.skipif(sys.platform != "darwin" or shutil.which("dns-sd") is None, reason="needs macOS's dns-sd")
def test_the_announcement_is_seen_on_the_network_and_ends_with_medbot():
    name = f"medbot test {uuid.uuid4().hex[:8]}"
    a = an.Announcer(47999, 48000, name=name)
    assert a.start() and a.running
    try:
        seen = ""
        for _ in range(3):
            browse = subprocess.Popen(["dns-sd", "-B", an.SERVICE, "local"], stdout=subprocess.PIPE, text=True)
            time.sleep(2)
            browse.terminate()
            seen = browse.communicate(timeout=5)[0]
            if name in seen:
                break
        assert name in seen
    finally:
        a.close()
    assert not a.running


@pytest.mark.skipif(sys.platform != "darwin" or shutil.which("dns-sd") is None, reason="needs macOS's dns-sd")
def test_the_txt_is_what_dns_sd_resolves():
    name = f"medbot test {uuid.uuid4().hex[:8]}"
    a = an.Announcer(47999, 48000, name=name, addresses=lambda: [("en12", "169.254.10.20"), ("utun1", "100.100.1.2")])
    assert a.start()
    try:
        look = subprocess.Popen(["dns-sd", "-L", name, an.SERVICE, "local"], stdout=subprocess.PIPE, text=True)
        time.sleep(3)
        look.terminate()
        seen = look.communicate(timeout=5)[0]
    finally:
        a.close()
    assert "scan=48000" in seen and "pose=47999" in seen and "cable=169.254.10.20" in seen and "tail=100.100.1.2" in seen
