"""What is connected now: one honest list of medbot's links, for /api/links.

Each link says one of five states, worked out when the page asks, from what
medbot already holds (the drive's last write, the watchdog's acks, MediaMTX's
path, /api/pose's two blocks, the scan listener). Nothing is measured twice,
and nothing here sends anything to the robot.

    up       something came back lately: it is connected
    stale    it was connected, but nothing came for a while (or it is limited)
    down     not connected; "todo" says what to do
    off      not set up in this medbot (an option was not given)
    unknown  medbot cannot know: it sends and nothing comes back (the controller
             without the watchdog), or the camera is closed until a page watches

"up" is never given from an old value: every age is taken against the clock
at the moment of the answer. The one check that leaves the laptop is the
internet check: one TCP connection to a public address, at most once every
CHECK_S seconds, only while a page asks, in a thread.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from typing import Callable

from .fleet_sites import SimulatedLink
from .lite3 import ACK_FRESH_S, Lite3Link, source_for
from .video import camera_source

STATES = ("up", "stale", "down", "off", "unknown")
WORDS = {"up": "connected", "stale": "late", "down": "not connected", "off": "not set up", "unknown": "no answer expected"}
LATE_S = 10.0  # stale for this long after the last sign, then down
# The order the page reads them in, and the order "first" picks from: what stops a mission first.
ORDER = ("controller", "watchdog", "camera", "phone", "odometry", "scan", "internet")

PROBE = ("1.1.1.1", 443)  # a public address: nothing of ours, nothing is sent but the TCP handshake
CHECK_S = 15.0  # the internet check runs at most this often
CHECK_TIMEOUT_S = 1.5
NO_CHECK_ENV = "MEDBOT_NO_NETWORK_CHECK"  # set by the tests: no connection leaves the laptop


def ago(seconds: float | None) -> str:
    if seconds is None:
        return "never"
    if seconds < 10:
        return f"{seconds:.1f} s ago"
    if seconds < 120:
        return f"{seconds:.0f} s ago"
    return f"{seconds / 60:.0f} min ago"


def link(id: str, name: str, end: str, state: str, *, word: str | None = None, number: str | None = None,
         detail: str = "", todo: str | None = None) -> dict:  # fmt: skip
    if state not in STATES:  # a real check: an assert is gone under python -O
        raise ValueError(f"link {id!r}: unknown state {state!r}; expected one of {', '.join(STATES)}")
    return {"id": id, "name": name, "end": end, "state": state, "word": word or WORDS[state], "number": number, "detail": detail,
            "todo": todo}  # fmt: skip


# --- the laptop's own network ---------------------------------------------------------------


def route_interface(host: str = PROBE[0]) -> str | None:
    """The interface the OS would send to 'host' through, or None when there is no route. Sends nothing."""
    if sys.platform == "darwin" and shutil.which("route"):
        cmd, pattern = ["route", "-n", "get", host], r"interface:\s*(\S+)"
    elif shutil.which("ip"):
        cmd, pattern = ["ip", "route", "get", host], r"\bdev\s+(\S+)"
    else:
        return None
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(pattern, out)
    return m.group(1) if m else None


def internet() -> bool:
    try:
        with socket.create_connection(PROBE, timeout=CHECK_TIMEOUT_S):
            return True
    except OSError:
        return False


class Network:
    """The laptop's interface and its internet, checked at most every CHECK_S, in a thread, only when asked."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, check: Callable[[], tuple[str | None, bool]] | None = None) -> None:
        self.clock = clock
        self._custom = check is not None  # a test's own check runs even with NO_CHECK_ENV
        self._check = check or (lambda: (route_interface(), internet()))
        self.result: tuple[str | None, bool] | None = None
        self.at: float | None = None  # when the last check ended
        self._task: asyncio.Task | None = None

    def ask(self) -> None:
        """Start a check when the last one is old and none runs."""
        if os.environ.get(NO_CHECK_ENV) and not self._custom:
            return
        if self._task is not None and not self._task.done():
            return
        if self.at is not None and self.clock() - self.at < CHECK_S:
            return
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        try:
            self.result = await asyncio.to_thread(self._check)
        except Exception:
            self.result = (None, False)
        self.at = self.clock()

    def snapshot(self) -> dict:
        if os.environ.get(NO_CHECK_ENV) and not self._custom:
            return link("internet", "Internet", "internet", "off", word="not checked", detail="The internet check is switched off here.")
        self.ask()
        if self.result is None:
            return link("internet", "Internet", "internet", "unknown", word="checking", detail="The first check is under way.")
        age = self.clock() - self.at
        iface, online = self.result
        when = f"Checked {ago(age)}."
        if age > 4 * CHECK_S:  # the checks stopped: the answer is too old to say up
            return link("internet", "Internet", "internet", "stale", number=iface, detail=f"No check for a while. {when}",
                        todo="Reload the page; if this stays, restart medbot.")  # fmt: skip
        if iface is None:
            return link("internet", "Internet", "internet", "down", word="no network", detail=f"This laptop has no route out. {when}",
                        todo="Join a wifi or plug in a cable. The robot's own wifi has no internet: use a second link for Gemini and Gradium.")  # fmt: skip
        if not online:
            return link("internet", "Internet", "internet", "down", word="no internet", number=iface,
                        detail=f"On {iface}, but nothing on the internet answers. {when}",
                        todo="Gemini and the interview's text need the internet: add a second link (a phone hotspot or a cable).")  # fmt: skip
        return link("internet", "Internet", "internet", "up", number=iface, detail=f"Through {iface}. {when}")


# --- all of them ------------------------------------------------------------------------------


class Links:
    """Reads the states medbot already keeps. 'scan' is set after create_app (phonescan.mount)."""

    def __init__(self, lite3: Lite3Link, driver, video, *, video_on: bool, phone=None, robot=None, scan=None,
                 network: Network | None = None, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time) -> None:  # fmt: skip
        self.lite3, self.driver, self.video, self.video_on = lite3, driver, video, video_on
        self.phone, self.robot, self.scan = phone, robot, scan
        self.network = network or Network(clock)
        self.clock, self.wall = clock, wall
        self._since: dict[str, tuple[str, float]] = {}

    async def snapshot(self) -> dict:
        if isinstance(self.lite3, SimulatedLink):
            return {"at": round(self.wall(), 3), "first": None, "links": [
                link(key, key.capitalize(), "simulation", "off", detail="Offline in the station preview.") for key in ORDER
            ]}
        got = {
            "controller": self.controller(),
            "watchdog": self.watchdog(),
            "camera": await self.camera(),
            "phone": self.phone_pose(),
            "odometry": self.odometry(),
            "scan": self.scan_listener(),
            "internet": self.network.snapshot(),
        }
        now = self.clock()
        out = []
        for id in ORDER:
            item = got[id]
            seen = self._since.get(id)
            if seen is None or seen[0] != item["state"]:
                self._since[id] = seen = (item["state"], now)
            out.append(item | {"since_s": round(now - seen[1], 1)})
        first = next((i for state in ("down", "stale") for i in out if i["state"] == state and i["todo"]), None)
        return {"at": round(self.wall(), 3), "links": out, "first": None if first is None else {"id": first["id"], "name": first["name"], "state": first["state"], "todo": first["todo"]}}

    # --- the robot ---------------------------------------------------------------------

    def controller(self) -> dict:
        k = self.lite3
        host, port = k.address
        try:
            source = source_for(host, port)
        except OSError:
            return link("controller", "Controller", "robot", "down", word="no route", detail=f"No route to {host}: this laptop has no network.",
                        todo="Join the robot's wifi, or plug a cable into the robot's Ethernet port.")  # fmt: skip
        if ipaddress.ip_address(source) not in k.robot_net:
            return link("controller", "Controller", "robot", "down", word="wrong network",
                        detail=f"This laptop would send from {source}, outside the robot's network {k.robot_net}.",
                        todo="Join the robot's wifi, or plug a cable into the robot's Ethernet port.")  # fmt: skip
        if self.driver.link_ok is False:
            return link("controller", "Controller", "robot", "down", word="send failed", detail=f"The last command did not leave: {k.last_error}",
                        todo="Check this laptop's network to the robot.")  # fmt: skip
        through = "through the watchdog" if k.relay else "straight"
        return link("controller", "Controller", "robot", "unknown", word="sent, no answer expected", number=f"{host}:{port}",
                    detail=f"On the robot's network; commands go {through}. The controller sends nothing back, so medbot cannot see it.",
                    todo=None if k.relay else "To see the robot side answer, run the watchdog on the robot and start medbot with --relay.")  # fmt: skip

    def watchdog(self) -> dict:
        k = self.lite3
        if not k.relay:
            return link("watchdog", "Watchdog", "robot", "off", detail="medbot sends straight to the controller (no --relay).",
                        todo="Run onboard/medbot_watchdog.py on the robot and start medbot with --relay HOST:PORT.")  # fmt: skip
        heard = k.heard  # reads the acks that came, as /api/status does
        where = "%s:%d" % k.address
        if k.acked_at is None:
            return link("watchdog", "Watchdog", "robot", "down", detail=f"No answer from the watchdog at {where} yet.",
                        todo="Start onboard/medbot_watchdog.py on the robot, and check the address in --relay.")  # fmt: skip
        age = self.clock() - k.acked_at
        number = f"answer {ago(age)}"
        if heard and age <= ACK_FRESH_S:
            moving = "the robot moves" if k.robot_moving else "the robot stands"
            return link("watchdog", "Watchdog", "robot", "up", number=number, detail=f"The watchdog at {where} answers; it says {moving}.")
        if age <= LATE_S:
            return link("watchdog", "Watchdog", "robot", "stale", number=number, detail=f"The watchdog at {where} answered {ago(age)}.",
                        todo="Wait a moment; if it stays, check the robot's wifi.")  # fmt: skip
        return link("watchdog", "Watchdog", "robot", "down", number=number, detail=f"The watchdog at {where} last answered {ago(age)}.",
                    todo="Check that the watchdog still runs on the robot, and the robot's wifi.")  # fmt: skip

    async def camera(self) -> dict:
        """The camera's link, with "source": whose picture it is ("robot", "stand-in", or "none" without video).

        The panel's camera card reads "source" from this answer (it asks for nothing itself): on the
        simulated twin, a stand-in's test picture or no video at all gives way to the twin's own view.
        """
        url = getattr(self.video, "camera_url", None)
        source = "none" if not self.video_on else camera_source(url) if url else "robot"
        return {**await self._camera(), "source": source}

    async def _camera(self) -> dict:
        if not self.video_on:
            return link("camera", "Camera", "robot", "off", detail="medbot was started with --no-video: no MediaMTX.",
                        todo="Start medbot without --no-video.")  # fmt: skip
        s = await self.video.detail()
        if not s.get("ok"):
            why = s.get("detail") or "MediaMTX does not answer"
            todo = "Run ./scripts/get-mediamtx.sh, then start medbot again." if "missing" in why else "Restart medbot: its MediaMTX is not running."
            return link("camera", "Camera", "robot", "down", word="no video server", detail=why + ".", todo=todo)
        viewers, lost = s.get("viewers", 0), s.get("lost")
        parts = [f"{viewers} watching"] + ([f"{lost} packets lost"] if lost is not None else [])
        if s.get("streaming"):
            return link("camera", "Camera", "robot", "up", number=" · ".join(parts), detail="The robot's camera sends its picture to MediaMTX.")
        if viewers == 0:
            return link("camera", "Camera", "robot", "unknown", word="opens when watched",
                        detail="MediaMTX opens the camera when a page shows it, and nobody watches now.")  # fmt: skip
        return link("camera", "Camera", "robot", "down", number=parts[0], detail="A page watches, but the camera sends nothing.",
                    todo="Check the camera service on the robot (onboard/medbot-camera.service) and --camera.")  # fmt: skip

    def odometry(self) -> dict:
        r = self.robot
        if r is None:
            return link("odometry", "Odometry", "robot", "off", detail="No --robot-odom: the robot's leg odometry is not read.",
                        todo="Start medbot with --robot-odom (docs/position.md).")  # fmt: skip
        o = r.snapshot(r.clock())  # the same block as /api/pose's "robot"
        if o["state"] == "fresh":
            return link("odometry", "Odometry", "robot", "up", number=f"{o['rate']:.0f}/s · {ago(o['age'])}",
                        detail="The leg odometry comes from the Jetson." + (" The robot lies down." if o["standing"] is False else ""))  # fmt: skip
        if o["state"] == "none":
            why = o["ended"] or o["error"] or f"Nothing came from the {o['source']} yet."
            return link("odometry", "Odometry", "robot", "down", detail=why if why.endswith(".") else why + ".",
                        todo="Start onboard/jetson_odom_reader.py and pass its lines to --robot-odom (docs/position.md).")  # fmt: skip
        state = "stale" if o["age"] <= LATE_S and not o["ended"] else "down"
        return link("odometry", "Odometry", "robot", state, number=ago(o["age"]),
                    detail=(o["ended"] + ". " if o["ended"] else "") + f"The last line came {ago(o['age'])}.",
                    todo="Check the odometry reader and the network to the Jetson.")  # fmt: skip

    # --- the phone -----------------------------------------------------------------------

    def phone_pose(self) -> dict:
        p = self.phone
        if p is None:
            return link("phone", "Phone pose", "phone", "off", detail="No --phone-pose: medbot does not listen for the phone.",
                        todo="Start medbot with --phone-pose PORT (docs/position.md).")  # fmt: skip
        s = p.snapshot()  # the same block as /api/pose's "phone"
        port = s["listening"].rsplit(":", 1)[-1]
        if s["state"] == "waiting":
            return link("phone", "Phone pose", "phone", "down", detail=f"Listening on UDP {s['listening']}; no pose came yet.",
                        todo=f"On the phone: open the app, type this laptop's address and port {port}, and press Start.")  # fmt: skip
        sender = f" from {s['sender']}" if s.get("sender") else ""
        if s["state"] == "stale":
            state = "stale" if s["age"] <= LATE_S else "down"
            return link("phone", "Phone pose", "phone", state, number=ago(s["age"]), detail=f"The last pose came{sender} {ago(s['age'])}.",
                        todo="Bring the app to the front, and check the phone's network.")  # fmt: skip
        number = f"{s['rate']:.0f}/s · {ago(s['age'])}"
        if s["state"] == "limited":
            return link("phone", "Phone pose", "phone", "stale", word="tracking limited", number=number,
                        detail=f"Poses come{sender}, but the phone tracks with limits ({s['track']}).",
                        todo="Hold the phone still and point it at a part of the room with detail and light.")  # fmt: skip
        return link("phone", "Phone pose", "phone", "up", number=number, detail=f"Poses come{sender}; tracking is normal.")

    def scan_listener(self) -> dict:
        sc = self.scan
        if sc is None:
            return link("scan", "Phone scan", "phone", "off", detail="No --phone-scan: medbot takes no scan from the phone.",
                        todo="Start medbot with --phone-scan PORT (it needs --phone-pose).")  # fmt: skip
        s = sc.snapshot()
        last = s["last"]
        if last is None:
            said = "No scan came yet."
            number = None
        else:
            age = max(0.0, self.wall() - last["at"])
            said = {"done": "The last scan made a map", "failed": "The last scan failed", "refused": "The last scan was refused"}.get(last["t"], "The last scan ended")
            said += f", {ago(age)}."
            number = f"last {ago(age)}"
        if s["state"] == "receiving":
            word, number = "receiving", f"{s['received'] or 0:,} of {s['of'] or 0:,} bytes"
        elif s["state"] in ("checking", "making", "modelling"):
            word = "making the map"
        else:
            word = "listening"
        return link("scan", "Phone scan", "phone", "up", word=word, number=number, detail=f"Listening on TCP {s['listening']}. {said}")
