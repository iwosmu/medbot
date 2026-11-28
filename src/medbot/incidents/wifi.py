"""The laptop's own wifi signal, measured: what GET /api/wifi gives.

macOS is asked with `system_profiler SPAirPortDataType -json`. That takes
about 4.5 s, so a thread asks and the route only reads the last answer.

The network's name never leaves this file. system_profiler's output has
it, and the names of every network nearby: parse() takes two numbers and
one yes-or-no out of it and the rest is dropped. Nothing of the output is
logged, not even in an error.

On anything but macOS, with wifi off, and on any error: no reading (None).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import subprocess
import sys
import threading
import time
from typing import Callable

log = logging.getLogger("medbot.wifi")

ROBOT_NET = "192.168.2.0/24"  # the robot's wifi; the robot is 192.168.2.1 on it
PROFILER = ["/usr/sbin/system_profiler", "SPAirPortDataType", "-json"]
IFCONFIG = ["/sbin/ifconfig"]
PERIOD_S = 10.0  # from one question to the next
TIMEOUT_S = 20.0  # for one question; it takes 4.5 s when all is well
START_DELAY_S = 1.0  # a server that lives shorter than this (a test) never asks macOS
IDLE_S = 30.0  # nobody read the answer for this long: stop asking. The page reads every 10 s
STALE_S = 30.0  # an answer older than this is not given: it says nothing about now
SIGNAL = re.compile(r"\s*(-?\d{1,3}) dBm / (-?\d{1,3}) dBm\s*")  # "-67 dBm / -94 dBm": signal, noise
HIDDEN = "<redacted>"  # what macOS gives in place of the name to a program it does not trust with it


def parse(text: str) -> dict | None:
    """The joined network's signal out of system_profiler's JSON: rssi and noise in dBm, and ssid_known.

    ssid_known says that macOS named the network, not what the name is.
    None when no interface is joined to a network (wifi off, or not
    connected), and for anything that is not the output we know.
    """
    try:
        for interface in json.loads(text)["SPAirPortDataType"][0]["spairport_airport_interfaces"]:
            joined = interface.get("spairport_current_network_information") or {}
            m = SIGNAL.fullmatch(str(joined.get("spairport_signal_noise", "")))
            if m:
                name = joined.get("_name")
                return {"rssi": int(m.group(1)), "noise": int(m.group(2)), "ssid_known": isinstance(name, str) and name not in ("", HIDDEN)}
    except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
        pass
    return None


def addresses(ifconfig: str) -> list[str]:
    """This laptop's IPv4 addresses, out of ifconfig's output."""
    return re.findall(r"^\s*inet (\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", ifconfig, re.M)


def on_robot_net(own: list[str], net: str = ROBOT_NET) -> bool:
    """True when one of the laptop's addresses is in the robot's network."""
    try:
        network = ipaddress.ip_network(net, strict=False)
    except ValueError:
        return False
    for address in own:
        try:
            if ipaddress.ip_address(address) in network:
                return True
        except ValueError:
            continue
    return False


class Probe:
    """Asks for the wifi signal in a thread, every PERIOD_S, while somebody reads the answer.

    'ask' gives one reading (rssi, noise, ssid_known, on_robot_net) or None,
    and may raise. With none, macOS is asked; tests set their own.
    """

    def __init__(
        self, ask: Callable[[], dict | None] | None = None, *, robot_net: str = ROBOT_NET, period_s: float = PERIOD_S,
        start_delay_s: float = START_DELAY_S, idle_s: float = IDLE_S, stale_s: float = STALE_S,
    ) -> None:
        self.robot_net = robot_net
        self.period_s, self.start_delay_s, self.idle_s, self.stale_s = period_s, start_delay_s, idle_s, stale_s
        self.ask = ask
        self._lock = threading.Lock()
        self._last: tuple[dict, float] | None = None  # the reading, and when it came
        self._read_at = 0.0  # when somebody last read it
        self._failing = False
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._child: subprocess.Popen | None = None

    def start(self) -> None:
        """Start asking. Nothing happens on a system that is not macOS, or when it runs already."""
        if self.ask is None and sys.platform != "darwin":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._wake.clear()
        self._read_at = time.monotonic()  # the first answers are asked for unread: the page that opens finds one
        self._thread = threading.Thread(target=self._run, name="medbot-wifi", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop asking, and end a question that is under way. Safe on a probe that never started."""
        self._stop.set()
        self._wake.set()
        self._end_child()
        if self._thread is not None:
            self._thread.join(2.0)

    def reading(self) -> dict | None:
        """The last answer with its age, as /api/wifi gives it; None when there is none or it is too old."""
        self._read_at = time.monotonic()
        self._wake.set()
        with self._lock:
            last = self._last
        if last is None:
            return None
        got, at = last
        age = time.monotonic() - at
        if age > self.stale_s:
            return None
        return {"rssi": got["rssi"], "noise": got["noise"], "ssid_known": got["ssid_known"], "on_robot_net": got["on_robot_net"], "age_s": round(age, 1), "source": "measured"}

    # --- the thread -------------------------------------------------------------

    def _run(self) -> None:
        if self._stop.wait(self.start_delay_s):
            return
        while not self._stop.is_set():
            if time.monotonic() - self._read_at > self.idle_s:
                # No panel is open: the question costs the laptop's battery for nobody. reading() wakes us.
                self._wake.wait()
                self._wake.clear()
                continue
            began = time.monotonic()
            self._ask_once()
            self._stop.wait(max(0.0, self.period_s - (time.monotonic() - began)))

    def _ask_once(self) -> None:
        try:
            got = (self.ask or self._ask_macos)()
            failed = None
        except Exception as e:  # never out of the thread, and never into the route
            got, failed = None, type(e).__name__
        if failed and not self._failing and not self._stop.is_set():
            log.warning("no wifi reading: %s", failed)  # the kind of error only: its text may quote the output
        self._failing = bool(failed)
        with self._lock:
            self._last = None if got is None else (got, time.monotonic())

    def _ask_macos(self) -> dict | None:
        got = parse(self._output_of(PROFILER))
        if got is None:
            return None
        return got | {"on_robot_net": on_robot_net(addresses(self._output_of(IFCONFIG)), self.robot_net)}

    def _output_of(self, command: list[str]) -> str:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self._child = child
        try:
            if self._stop.is_set():  # stop() looked before the child was there
                child.kill()
            out, _ = child.communicate(timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise
        finally:
            self._child = None
        if child.returncode != 0:
            raise subprocess.CalledProcessError(child.returncode, command[0])
        return out

    def _end_child(self) -> None:
        child = self._child
        if child is not None:
            try:
                child.kill()
            except OSError:
                pass  # it ended by itself
