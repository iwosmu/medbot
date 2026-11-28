"""A floor with a coverage edge, driven from the real medbot page, in real time.

`FloorRelay` runs the real watchdog (onboard/medbot_watchdog.py) in this
process, on real UDP, so medbot talks to it with `--relay`. Behind the
watchdog is a `Floor`: a simulated robot, or, with `forward`, a guess of
where the real robot is while the watchdog's commands also go to it.

The link between medbot and the watchdog is cut where the Floor leaves the
coverage, or when `cut` is set. That is how a lost link is shown without
Cerber (scripts/fake-robot.py --floor) and how it is staged with Cerber when
the watchdog cannot run on the robot (scripts/staged-link-loss.py).

The coverage is an edge some metres ahead of the start by default
(`coverage`). With a space (medbot.space, issue #32; `run_floor(space=)`,
fake-robot.py --space) the floor is the space every simulation shares: its
walls, its start, and the twin's signal model from its access point
(medbot.sim.SpaceWorld).

With `odom_hz` the watchdog also hears the Floor's simulated leg odometry, as
it hears onboard/odom_bridge.py with --odom-link, and walks back by it.
"""

from __future__ import annotations

import ipaddress
import json
import math
import select
import signal
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .lite3 import source_for
from .sim import Floor, OdomFeed, OdomPort, SpaceWorld, wd

CONTROLLER = ("controller", 0)  # what the watchdog thinks it sends to; FloorRelay takes it from there
STATES = ("drive", "back", "wait", "probe", "listen", "hold")


def coverage(edge: float, strip: float) -> Callable[[float, float], bool]:
    """Coverage up to `edge` metres ahead of the start. strip > 0: only a strip that wide is dead."""
    return lambda x, y: x < edge or (strip > 0 and x > edge + strip)


class FloorRelay:
    def __init__(
        self,
        listen: tuple[str, int],
        covered: Callable[[float, float], bool],
        floor: Floor | None = None,
        forward: tuple[str, int] | None = None,
        on_frame: Callable[[bytes], None] | None = None,
        odom_hz: float | None = None,
        **watchdog_options,
    ):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(listen)
        self.address = self.sock.getsockname()
        self.covered = covered
        self.floor = floor or Floor()
        self.cut = False  # True: the link is staged as lost, wherever the robot is
        # False after a STOP went through a staged loss: the link is up everywhere until a new loss is staged.
        self.staging = True
        self.forward = forward
        self.forward_error: str | None = None
        self.on_frame = on_frame
        self.track: list[tuple[float, float]] = [(self.floor.x, self.floor.y)]
        self._out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if forward else None
        self._net = ipaddress.ip_network(f"{forward[0]}/24", strict=False) if forward else None
        self._net_ok, self._net_checked = False, 0.0
        self._axes = {wd.VX: 0.0, wd.VY: 0.0, wd.YAW: 0.0}
        # The watchdog gets this object as its socket: see sendto() below.
        if odom_hz and not forward:  # the real robot's odometry is not this Floor's
            watchdog_options.setdefault("odom_sock", OdomPort())
        self.dog = wd.Watchdog(None, CONTROLLER, sock=self, **{"walk_back": True, **watchdog_options})
        self.odom = OdomFeed(self.floor, self.dog, odom_hz) if odom_hz and not forward else None

    @property
    def linked(self) -> bool:
        return not self.staging or (not self.cut and self.covered(self.floor.x, self.floor.y))

    def stage(self, cut: bool) -> None:
        """Lose the link by hand (True) or bring it back (False). The coverage edge counts again."""
        self.cut = cut
        self.staging = True

    @staticmethod
    def _is_stop(data: bytes) -> bool:
        """A zero velocity or the manual-mode frame: what medbot's STOP is made of."""
        if len(data) == wd.VELOCITY.size:
            return wd.VELOCITY.unpack(data)[3] == 0.0
        return len(data) == wd.SIMPLE.size and wd.SIMPLE.unpack(data)[0] == wd.MANUAL_MODE

    def _stop_through(self) -> None:
        """With the real robot, the page's STOP beats the staging: the real wifi is up, so a
        person must not lose the stop because we pretend the link is gone."""
        self.dog.stop("STOP from the page: it goes through the staged loss")
        self.dog.state = wd.WAIT  # as after a walk back: the page asks, nothing drives until the answer
        self.staging = False
        print("STOP from the page went through. The staged loss is over: the link is up everywhere until Enter.", flush=True)

    # --- the watchdog's socket -------------------------------------------------------

    def getsockname(self):
        return self.address

    def sendto(self, frame: bytes, address) -> None:
        if address != CONTROLLER:  # an ack to medbot: it gets through only while there is a link
            if self.linked:
                try:
                    self.sock.sendto(frame, address)
                except OSError:
                    pass
            return
        if self.forward and not self._to_the_robot(frame):
            return  # the robot did not get it, so the guess of its place must not move
        if self.on_frame:
            self.on_frame(frame)
        if len(frame) == wd.VELOCITY.size:
            code, _, _, value = wd.VELOCITY.unpack(frame)
            self._axes[code] = value
            self.floor.command(self._axes[wd.VX], self._axes[wd.VY], -self._axes[wd.YAW])  # the wire's yaw is flipped

    def _to_the_robot(self, frame: bytes) -> bool:
        """Pass one frame on to the real controller. Refused when this laptop is off the robot's network."""
        now = time.monotonic()
        try:
            if now - self._net_checked > 0.5:
                self._net_checked = now
                source = source_for(*self.forward)
                self._net_ok = ipaddress.ip_address(source) in self._net
                if not self._net_ok:
                    self.forward_error = f"this laptop is not on the robot's network {self._net} (it would send from {source})"
            if not self._net_ok:
                return False
            self._out.sendto(frame, self.forward)
        except OSError as e:
            self.forward_error = str(e)
            self._net_ok = False
            return False
        self.forward_error = None
        return True

    def close(self) -> None:
        self.sock.close()
        if self._out is not None:
            self._out.close()

    # --- real time -------------------------------------------------------------------

    def serve(self, should_run: Callable[[], bool] = lambda: True) -> None:
        last = time.monotonic()
        while should_run():
            ready, _, _ = select.select([self.sock], [], [], 0.02)
            if ready:
                try:
                    data, sender = self.sock.recvfrom(256)
                except OSError:
                    data = None  # e.g. an ICMP error from an earlier send
                if data is not None and self.linked:
                    self.dog.on_datagram(data, sender)
                elif data is not None and self.forward and self._is_stop(data) and (self.dog.moving or self.dog.state in (wd.BACK, wd.PROBE, wd.LISTEN)):
                    self._stop_through()
            self.dog.tick()
            now = time.monotonic()
            self.floor.step(now - last)
            last = now
            if self.odom is not None:
                self.odom(now)
            x, y = self.track[-1]
            if math.hypot(self.floor.x - x, self.floor.y - y) > 0.02:
                self.track.append((self.floor.x, self.floor.y))
                del self.track[:-3000]

    def pose(self) -> dict:
        return {
            "x": self.floor.x,
            "y": self.floor.y,
            "heading": self.floor.heading,
            "state": STATES[self.dog.state],
            "leg": self.dog.leg,
            "moving": self.dog.moving,
            "linked": self.linked,
            "cut": self.cut,
            "staging": self.staging,
            "track": [[round(x, 3), round(y, 3)] for x, y in list(self.track)],
            "forward": f"{self.forward[0]}:{self.forward[1]}" if self.forward else None,
            "forward_error": self.forward_error,
        }


def serve_picture(relay: FloorRelay, port: int, edge: float, strip: float) -> ThreadingHTTPServer:
    """One page on 127.0.0.1 that draws the floor: the coverage, the track, the robot, the watchdog's state.

    When the relay's floor is in a space (SpaceWorld) it draws the space instead: the closed map's
    walls (/space.png), the access point, and the dBm at the robot; edge and strip mean nothing then."""
    world = relay.floor.world
    walls_png = world.walls_png() if world is not None else None
    about = None
    if world is not None:
        g = world.grid
        about = {"name": world.space.name, "width": g.width, "height": g.height, "res": g.res, "origin": [g.origin_x, g.origin_y],
                 "access_point": list(world.access_point), "lost_dbm": world.lost_dbm}  # fmt: skip

    def data() -> dict:
        out = {**relay.pose(), "edge": edge, "strip": strip}
        if world is not None:
            dbm, walls = world.signal(relay.floor.x, relay.floor.y)
            out |= {"space": about, "dbm": round(dbm), "walls": walls, "bumped": relay.floor.bumped}
        return out

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/pose.json":
                body, kind = json.dumps(data()).encode(), "application/json"
            elif self.path == "/space.png" and walls_png is not None:
                body, kind = walls_png, "image/png"
            elif self.path == "/":
                body, kind = PAGE.encode(), "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run_floor(
    listen: tuple[str, int],
    edge: float,
    strip: float = 0.0,
    forward: tuple[str, int] | None = None,
    picture_port: int = 8001,
    on_frame: Callable[[bytes], None] | None = None,
    enter_cuts: bool = False,
    space: SpaceWorld | None = None,
    floor_knobs: dict | None = None,
    odom_hz: float | None = None,
    **watchdog_options,
) -> None:
    """Run until Ctrl-C. `enter_cuts`: Enter in this terminal cuts the link, Enter again brings it back.

    `space`: the floor is that space (its walls, its start, the signal from its access point) and
    `edge` and `strip` are not used. `floor_knobs`: the simulated robot's (Floor's lag_s, back_gain,
    odom_scale, ...). `odom_hz`: the watchdog hears its leg odometry (--odom-link)."""
    knobs = floor_knobs or {}
    if space is None:
        relay = FloorRelay(listen, coverage(edge, strip), floor=Floor(**knobs), forward=forward, on_frame=on_frame, odom_hz=odom_hz, **watchdog_options)
    else:
        relay = FloorRelay(listen, space.covered, floor=space.floor(**knobs), forward=forward, on_frame=on_frame, odom_hz=odom_hz, **watchdog_options)
    server = serve_picture(relay, picture_port, edge, strip)
    print(f"watchdog on udp {relay.address[0]}:{relay.address[1]}, the floor at http://127.0.0.1:{server.server_address[1]}", flush=True)
    if enter_cuts:

        def keys() -> None:
            for _ in sys.stdin:
                relay.stage(not relay.cut)
                print("LINK CUT (Enter brings it back)" if relay.cut else "link back (it is still lost past the edge)", flush=True)

        threading.Thread(target=keys, daemon=True).start()
    running = [True]

    def finish(signum, _frame) -> None:  # a closed terminal or a kill must stop the robot too
        running[0] = False

    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), finish)
    try:
        relay.serve(lambda: running[0])
    except KeyboardInterrupt:
        pass
    finally:
        if relay.dog.moving:
            relay.dog.stop("shutting down")
        server.shutdown()
        relay.close()


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>medbot floor</title>
<style>
  :root { color-scheme: light dark; --bg: #f6f6f4; --ink: #1c1c1a; --muted: #6d6d68; --ok: #2f7d4f; --bad: #b3372c; --track: #2b5fb3; }
  @media (prefers-color-scheme: dark) { :root { --bg: #161615; --ink: #ecece8; --muted: #9a9a94; --ok: #58b47e; --bad: #e0685c; --track: #7fa8ea; } }
  body { margin: 0; padding: 16px; background: var(--bg); color: var(--ink); font: 15px/1.4 system-ui, sans-serif; }
  h1 { font-size: 17px; margin: 0 0 4px; }
  p { margin: 0 0 10px; color: var(--muted); }
  #state { font-weight: 600; color: var(--ink); }
  canvas { width: 100%; max-width: 1000px; aspect-ratio: 2 / 1; border: 1px solid color-mix(in srgb, var(--ink) 20%, transparent); border-radius: 6px; display: block; }
</style>
</head>
<body>
<h1>The floor</h1>
<p><span id="state">…</span> <span id="facts"></span></p>
<canvas id="floor" width="1600" height="800"></canvas>
<script>
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const SAY = { drive: "driving", back: "link lost: walking back", wait: "walked back: waiting for the person's answer", probe: "looking for connection" };
const canvas = document.getElementById("floor"), g = canvas.getContext("2d");
let walls = null;  // the space's closed map, once it is asked for

function robot(x, y, p) {
  g.save(); g.translate(x, y); g.rotate(-p.heading);
  g.fillStyle = p.linked ? css("--ok") : css("--bad");
  g.beginPath(); g.moveTo(26, 0); g.lineTo(-16, 15); g.lineTo(-16, -15); g.closePath(); g.fill(); g.restore();
}

function drawSpace(p) {
  const W = canvas.width, H = canvas.height, s = p.space, mw = s.width * s.res, mh = s.height * s.res;
  const scale = Math.min(W / mw, H / mh), ox = (W - mw * scale) / 2, oy = (H - mh * scale) / 2;
  const X = (x) => ox + (x - s.origin[0]) * scale, Y = (y) => oy + (mh - (y - s.origin[1])) * scale;
  g.clearRect(0, 0, W, H);
  if (!walls) { walls = new Image(); walls.src = "/space.png"; }
  if (walls.complete && walls.naturalWidth) { g.imageSmoothingEnabled = false; g.drawImage(walls, ox, oy, mw * scale, mh * scale); }
  const [ax, ay] = s.access_point;
  g.fillStyle = css("--ok"); g.beginPath(); g.arc(X(ax), Y(ay), 10, 0, 2 * Math.PI); g.fill();
  g.fillStyle = css("--muted"); g.font = "24px system-ui, sans-serif"; g.fillText("access point", X(ax) + 14, Y(ay) - 12);
  g.fillRect(16, H - 14, scale, 4); g.fillText("1 m", 16, H - 22);
  g.strokeStyle = css("--track"); g.lineWidth = 4; g.lineJoin = "round"; g.beginPath();
  p.track.forEach(([x, y], i) => (i ? g.lineTo(X(x), Y(y)) : g.moveTo(X(x), Y(y))));
  g.lineTo(X(p.x), Y(p.y)); g.stroke();
  robot(X(p.x), Y(p.y), p);
}

function draw(p) {
  const W = canvas.width, H = canvas.height;
  const far = p.edge + Math.max(p.strip, 0) + 2.5, scale = W / (far + 1), ox = scale * 0.7, oy = H / 2;
  const X = (x) => ox + x * scale, Y = (y) => oy - y * scale;
  g.clearRect(0, 0, W, H);
  const zone = (x0, x1, colour) => { g.fillStyle = colour; g.globalAlpha = 0.13; g.fillRect(X(x0), 0, X(x1) - X(x0), H); g.globalAlpha = 1; };
  zone(-1, p.edge, css("--ok"));
  if (p.strip > 0) { zone(p.edge, p.edge + p.strip, css("--bad")); zone(p.edge + p.strip, far + 1, css("--ok")); }
  else zone(p.edge, far + 1, css("--bad"));
  g.fillStyle = css("--muted"); g.font = "24px system-ui, sans-serif";
  g.fillText("coverage", X(0) + 8, 34); g.fillText("no link", X(p.edge) + 8, 34);
  for (let m = 0; m <= far; m++) { g.fillRect(X(m), H - 14, 1, 14); g.fillText(m + " m", X(m) + 5, H - 8); }
  g.strokeStyle = css("--track"); g.lineWidth = 4; g.lineJoin = "round"; g.beginPath();
  p.track.forEach(([x, y], i) => (i ? g.lineTo(X(x), Y(y)) : g.moveTo(X(x), Y(y))));
  g.lineTo(X(p.x), Y(p.y)); g.stroke();
  robot(X(p.x), Y(p.y), p);
}

async function tick() {
  try {
    const p = await (await fetch("/pose.json")).json();
    document.getElementById("state").textContent = SAY[p.state] || p.state;
    document.getElementById("facts").textContent = "  ·  " + (p.linked ? "link" : p.cut ? "link cut by hand" : "no link here")
      + (p.space ? "  ·  " + p.dbm + " dBm, " + p.walls + " walls (lost at " + p.space.lost_dbm + " or lower)" + (p.bumped ? "  ·  against a wall" : "")
                 : "  ·  " + p.x.toFixed(2) + " m ahead")
      + (p.forward ? "  ·  commands go to " + p.forward : "  ·  simulated robot")
      + (p.forward_error ? "  ·  NOT SENT: " + p.forward_error : "");
    if (p.space) { document.querySelector("h1").textContent = "The floor: " + p.space.name; drawSpace(p); } else draw(p);
  } catch { document.getElementById("state").textContent = "the script is not answering"; }
}
tick(); setInterval(tick, 200);
</script>
</body>
</html>
"""
