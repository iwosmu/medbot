"""Tell the local network where medbot takes the phone's pose and scan (Bonjour, --announce).

The app (phone/) looks for this service when Connect is pressed, beside the
addresses it already knows. So it finds the laptop on any link the two share
with no address typed: the wifi, the phone's Personal Hotspot, or the USB
cable's own link-local network (169.254.x.x), which has no fixed address.

medbot does not speak multicast DNS itself: it asks the system's responder,
`dns-sd` on macOS or `avahi-publish` on Linux, and stops it when medbot
stops. Nothing comes in through it: the announcement only says
"_medbot-laptop._udp, port P, scan=S". With no responder, medbot says so and
goes on without it.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys

log = logging.getLogger(__name__)

SERVICE = "_medbot-laptop._udp"  # also in phone/Config/Info.plist and Wire.laptopType


def command(name: str, pose_port: int, scan_port: int | None, *, platform: str = sys.platform, which=shutil.which) -> list[str] | None:
    """The responder's command line that announces medbot, or None when there is no responder."""
    if not 0 < pose_port < 65536 or (scan_port is not None and not 0 < scan_port < 65536):
        raise ValueError("ports must be 1 to 65535")
    txt = [f"scan={scan_port}"] if scan_port else []
    if platform == "darwin" and which("dns-sd"):
        return ["dns-sd", "-R", name, SERVICE, "local", str(pose_port), *txt]
    if which("avahi-publish"):
        return ["avahi-publish", "-s", name, SERVICE, str(pose_port), *txt]
    return None


class Announcer:
    """One announcement for as long as medbot runs."""

    def __init__(self, pose_port: int, scan_port: int | None, *, name: str | None = None, **kw):
        self.name = name or f"medbot {pose_port}"
        self.cmd = command(self.name, pose_port, scan_port, **kw)
        self.proc: subprocess.Popen | None = None

    def start(self) -> bool:
        """True when the responder runs. False: no responder on this system (said in the log)."""
        if self.cmd is None:
            log.warning("--announce: no dns-sd or avahi-publish here; the app must be given the address")
            return False
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def close(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None
