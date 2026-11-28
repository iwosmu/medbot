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
    out = subprocess.run([sys.executable, "-m", "medbot", "--announce", "--no-video"], capture_output=True, text=True, timeout=60)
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
