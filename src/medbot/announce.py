"""Tell the local network where medbot takes the phone's pose and scan (Bonjour, --announce).

The app (phone/) looks for this service when Connect is pressed, beside the
addresses it already knows. So it finds the laptop on any link the two share
with no address typed: the wifi, the phone's Personal Hotspot, or the USB
cable's own link-local network (169.254.x.x), which has no fixed address.

medbot does not speak multicast DNS itself: it asks the system's responder,
`dns-sd` on macOS or `avahi-publish` on Linux, and stops it when medbot
stops. Nothing comes in through it: the announcement only says
"_medbot-laptop._udp, port P", and in its TXT record:

- scan=S: the scan port (TCP);
- pose=P: the pose port again, for a phone that does not resolve the service;
- cable=A[,B]: the laptop's addresses on the USB cable (169.254.x.x, or
  172.20.10.x from the phone's hotspot). The cable's link-local address
  changes at every replug, and the phone's own Bonjour may not see the cable
  at all (seen on 2026-11-28: the Mac's Network framework does not use a
  link-local-only interface). So the laptop says it, on every link, and says
  it again when it changes: the announcement is renewed within WATCH_S;
- tail=T: the laptop's Tailscale address (100.64.0.0/10), a way that works
  where a guest wifi drops TCP between its clients.

With no responder, medbot says so and goes on without it.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import shutil
import subprocess
import sys
import threading

log = logging.getLogger(__name__)

SERVICE = "_medbot-laptop._udp"  # also in phone/Config/Info.plist and Wire.laptopType
WATCH_S = 2.0  # how often the laptop's own addresses are read again
CABLE = (ipaddress.ip_network("169.254.0.0/16"), ipaddress.ip_network("172.20.10.0/28"))
TAILNET = ipaddress.ip_network("100.64.0.0/10")


def interface_addresses(text: str) -> list[tuple[str, str]]:
    """(interface, IPv4 address) pairs from the output of `ifconfig` (macOS) or `ip -4 -o addr show` (Linux)."""
    out: list[tuple[str, str]] = []
    name = None
    for line in text.splitlines():
        if m := re.match(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/", line):  # ip -o: one line per address
            out.append((m.group(1), m.group(2)))
        elif m := re.match(r"^([\w.-]+): flags=", line):  # ifconfig: the interface, then its lines
            name = m.group(1)
        elif name and (m := re.match(r"^\s+inet\s+(\d+\.\d+\.\d+\.\d+)\s", line)):
            out.append((name, m.group(1)))
    return out


def local_addresses(*, platform: str = sys.platform, run=subprocess.run) -> list[tuple[str, str]]:
    """This machine's IPv4 addresses, each with its interface. Empty when they cannot be read."""
    cmd = ["ifconfig"] if platform == "darwin" else ["ip", "-4", "-o", "addr", "show"]
    try:
        return interface_addresses(run(cmd, capture_output=True, text=True, timeout=5).stdout)
    except (OSError, subprocess.SubprocessError):
        return []


def facts(addresses: list[tuple[str, str]]) -> tuple[tuple[str, ...], str | None]:
    """The cable addresses and the Tailscale address among this machine's addresses."""
    cable, tail = [], None
    for _, text in addresses:
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            continue
        if any(ip in net for net in CABLE) and text != "172.20.10.1":  # .1 is the phone itself
            cable.append(text)
        elif ip in TAILNET and tail is None:
            tail = text
    return tuple(sorted(set(cable))), tail


def command(name: str, pose_port: int, scan_port: int | None, *, cable: tuple[str, ...] = (), tail: str | None = None,
            platform: str = sys.platform, which=shutil.which) -> list[str] | None:  # fmt: skip
    """The responder's command line that announces medbot, or None when there is no responder."""
    if not 0 < pose_port < 65536 or (scan_port is not None and not 0 < scan_port < 65536):
        raise ValueError("ports must be 1 to 65535")
    txt = [f"scan={scan_port}"] if scan_port else []
    if cable or tail:
        txt.append(f"pose={pose_port}")
    if cable:
        txt.append("cable=" + ",".join(cable))
    if tail:
        txt.append(f"tail={tail}")
    if platform == "darwin" and which("dns-sd"):
        return ["dns-sd", "-R", name, SERVICE, "local", str(pose_port), *txt]
    if which("avahi-publish"):
        return ["avahi-publish", "-s", name, SERVICE, str(pose_port), *txt]
    return None


class Announcer:
    """One announcement for as long as medbot runs, renewed when the laptop's cable or Tailscale address changes."""

    def __init__(self, pose_port: int, scan_port: int | None, *, name: str | None = None, addresses=None,
                 every: float = WATCH_S, platform: str = sys.platform, which=shutil.which):  # fmt: skip
        self.name = name or f"medbot {pose_port}"
        self.pose_port, self.scan_port, self.every = pose_port, scan_port, every
        self.platform, self.which = platform, which
        self.addresses = addresses if addresses is not None else (lambda: local_addresses(platform=platform))
        self.facts = facts(self.addresses())
        self.cmd = self._command()
        self.proc: subprocess.Popen | None = None
        self.renewed = 0
        self._stop = threading.Event()
        self._watch: threading.Thread | None = None
        self._lock = threading.Lock()

    def _command(self) -> list[str] | None:
        cable, tail = self.facts
        return command(self.name, self.pose_port, self.scan_port, cable=cable, tail=tail, platform=self.platform, which=self.which)

    def start(self) -> bool:
        """True when the responder runs. False: no responder on this system (said in the log)."""
        if self.cmd is None:
            log.warning("--announce: no dns-sd or avahi-publish here; the app must be given the address")
            return False
        self._spawn()
        self._stop.clear()
        self._watch = threading.Thread(target=self._watching, name="medbot-announce", daemon=True)
        self._watch.start()
        return True

    def _spawn(self) -> None:
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _watching(self) -> None:
        while not self._stop.wait(self.every):
            self.check()

    def check(self) -> bool:
        """Read the addresses again; announce anew when the cable's or Tailscale's changed. True when it did."""
        new = facts(self.addresses())
        with self._lock:
            if new == self.facts or self._stop.is_set() or self.proc is None:
                return False
            self.facts = new
            self.cmd = self._command()
            self._end()
            self._spawn()
            self.renewed += 1
        log.info("--announce: the laptop's addresses changed (cable %s, Tailscale %s): announced again", ",".join(new[0]) or "none", new[1] or "none")
        return True

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _end(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    def close(self) -> None:
        self._stop.set()
        if self._watch is not None:
            self._watch.join(5)
            self._watch = None
        with self._lock:
            self._end()
