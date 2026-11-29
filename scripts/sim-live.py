#!/usr/bin/env python3
"""Launch the unified MedBot simulation & live-connection testbed in one command.

    uv run scripts/sim-live.py                   # /panel: the simulated mission on space-v1 + live watchdog/phone/camera/links
    uv run scripts/sim-live.py --real-walk       # real-robot panel mode (--robot-odom + --allow-walk) vs stand-in
    uv run scripts/sim-live.py --no-video        # skip MediaMTX / test camera

Everything runs on 127.0.0.1 — nothing can reach Cerber.

What it starts together on spaces/space-v1:
  1. scripts/fake-robot.py           stand-in Cerber (UDP controller + phone poses + optional test camera)
  2. onboard/medbot_watchdog.py      REAL watchdog with --walk-back (1 m legs, 5 s listen, 0.15 m/s)
  3. Fault-injecting UDP proxies     press [c] to cut/restore watchdog link, [p] to freeze/resume phone poses
  4. medbot                          serves /panel, /, /voice/phone, /hub, /api/links, /api/twin/*

On /panel (all of it the simulated Cerber, the twin inside medbot; docs/panel.md "Run the simulation"):
  Search card    "Explore the building" or "Search this room": one simulated mission, two starts.
                 It looks for the space's hidden people (space.json) and any Person (simulation)
                 tag, and reports a find as an Injured person marked simulated.
  Link-loss walk-back card: "Walk back in legs" runs the robot's real watchdog on the twin; "Cut link" cuts
                 the simulated link. With it on, a mission pauses while the watchdog has the robot.
  The [c] key below cuts the link of the stand-in robot for the drive page, not the twin's.

While running (interactive terminal):
  [c]  Cut / restore Watchdog UDP link (watch Connections card + Drive page walk-back legs!)
  [p]  Freeze / resume Phone pose stream (watch Connections card go connected -> late -> down!)
  [s]  Upload a generated phone scan over TCP (watch /panel hot-reload the map with no restart!)
  [q]  Stop all processes cleanly.
"""

from __future__ import annotations

import argparse
import os
import select
import signal
import socket
import subprocess
import sys
import tempfile
import termios
import threading
import time
import tty
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPACE = ROOT / "spaces" / "space-v1" / "space-v1.yaml"
MEDIAMTX = ROOT / ".tools" / "mediamtx"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class UdpGate:
    """Bidirectional UDP proxy between a client and a target, with a live cut switch."""

    def __init__(self, target: tuple[str, int], name: str):
        self.target = target
        self.name = name
        self.cut = False
        self.running = True
        self.client_addr: tuple[str, int] | None = None
        self.front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.front.bind(("127.0.0.1", 0))
        self.back = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.back.bind(("127.0.0.1", 0))
        self.port = self.front.getsockname()[1]
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while self.running:
            ready, _, _ = select.select([self.front, self.back], [], [], 0.1)
            for s in ready:
                try:
                    data, addr = s.recvfrom(65535)
                except OSError:
                    continue
                if s is self.front:
                    self.client_addr = addr
                    if not self.cut:
                        try:
                            self.back.sendto(data, self.target)
                        except OSError:
                            pass
                else:
                    if not self.cut and self.client_addr is not None:
                        try:
                            self.front.sendto(data, self.client_addr)
                        except OSError:
                            pass

    def close(self) -> None:
        self.running = False
        self._thread.join(timeout=0.5)
        self.front.close()
        self.back.close()


def send_live_scan(scan_port: int) -> None:
    """Generate a quick synthetic room scan and send it to medbot's --phone-scan TCP port."""
    tmp = Path(tempfile.mkdtemp(prefix="medbot-sim-scan-"))
    ply = tmp / "live-scan.ply"
    try:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "fake-phone.py"), "--write-scan", str(ply)], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "fake-phone.py"), "--send-scan", f"127.0.0.1:{scan_port}", "--scan-file", str(ply)],
            check=True,
        )
    except Exception as e:
        print(f"\r\n[scan] failed: {e}", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description="Run the unified MedBot UI simulation + live-connection testbed.")
    p.add_argument("--map", type=Path, default=DEFAULT_SPACE, help=f"map YAML (default: {DEFAULT_SPACE.relative_to(ROOT)})")
    p.add_argument("--port", type=int, default=8000, help="medbot HTTP port (default: 8000)")
    p.add_argument("--data-dir", type=Path, default=None, help="mission data dir (default: fresh temp folder)")
    p.add_argument("--no-video", action="store_true", help="run without MediaMTX / test camera")
    p.add_argument("--real-walk", action="store_true", help="enable --allow-walk and simulated --robot-odom (switches /panel into Real Robot mode)")
    p.add_argument("--pause-ms", type=int, default=2000, help="watchdog pause before walk-back (default: 2000)")
    a = p.parse_args()

    if not a.map.exists():
        p.error(f"map not found: {a.map}")

    use_video = (not a.no_video) and MEDIAMTX.exists()
    data_dir = a.data_dir or Path(tempfile.mkdtemp(prefix="medbot-sim-live-"))
    data_dir.mkdir(parents=True, exist_ok=True)
    events_file = data_dir / "link-events.jsonl"

    robot_cmd_port = free_port()
    watchdog_port = free_port()
    phone_listen_port = free_port()
    scan_listen_port = free_tcp_port()

    # Fault-injectable UDP gates:
    #   medbot --relay -> wd_gate -> real medbot_watchdog.py -> fake-robot.py
    #   fake-robot --phone-to -> phone_gate -> medbot --phone-pose
    wd_gate = UdpGate(("127.0.0.1", watchdog_port), "watchdog")
    phone_gate = UdpGate(("127.0.0.1", phone_listen_port), "phone")

    procs: list[subprocess.Popen] = []

    def stop_all() -> None:
        wd_gate.close()
        phone_gate.close()
        for proc in reversed(procs):
            if proc.poll() is None:
                proc.terminate()
        for proc in reversed(procs):
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()

    # 1. Stand-in robot (controller + phone pose + optional fake camera)
    robot_cmd = [
        sys.executable, str(ROOT / "scripts" / "fake-robot.py"),
        "--port", str(robot_cmd_port),
        "--phone-to", f"127.0.0.1:{phone_gate.port}",
        "--phone-front-free", "6.0",
        "--start", "0.0,0.0,90",
        "--quiet",
    ]
    if not use_video:
        robot_cmd.append("--no-camera")
    procs.append(subprocess.Popen(robot_cmd))

    # 2. Real onboard watchdog with --walk-back (1 m legs, 5 s listen, 0.15 m/s)
    wd_cmd = [
        sys.executable, str(ROOT / "onboard" / "medbot_watchdog.py"),
        "--insecure-no-key",
        "--listen", f"127.0.0.1:{watchdog_port}",
        "--controller", f"127.0.0.1:{robot_cmd_port}",
        "--walk-back",
        "--pause-ms", str(a.pause_ms),
    ]
    procs.append(subprocess.Popen(wd_cmd, stderr=subprocess.DEVNULL))

    # 3. medbot server
    medbot_cmd = [
        sys.executable, "-m", "medbot", "--relay-insecure",
        "--host", "127.0.0.1",
        "--port", str(a.port),
        "--relay", f"127.0.0.1:{wd_gate.port}",
        "--map", str(a.map),
        "--phone-pose", f"127.0.0.1:{phone_listen_port}",
        "--phone-scan", str(scan_listen_port),
        "--events", str(events_file),
        "--data-dir", str(data_dir),
    ]
    if use_video:
        medbot_cmd += ["--camera", "rtsp://127.0.0.1:8554/fake"]
    else:
        medbot_cmd.append("--no-video")
    if a.real_walk:
        fixture = ROOT / "tests" / "fixtures" / "legodom-2026-11-28-cut.jsonl"
        if fixture.exists():
            medbot_cmd += ["--robot-odom", f"cmd:{sys.executable} {ROOT / 'scripts' / 'replay-odom.py'} {fixture} --loop"]
        medbot_cmd.append("--allow-walk")

    procs.append(subprocess.Popen(medbot_cmd))
    time.sleep(1.2)

    base = f"http://127.0.0.1:{a.port}"
    print("=" * 68)
    print("  MedBot Unified Simulation & Live-Connection Testbed")
    print("=" * 68)
    print(f"  3D Operator Panel : {base}/panel")
    print(f"  Drive / Teleop    : {base}/")
    print(f"  Phone Voice Tab   : {base}/voice/phone")
    print(f"  Capability Hub    : {base}/hub")
    print(f"  Map / Space       : {a.map}")
    print(f"  Mode              : {'REAL-WALK (--allow-walk + odom)' if a.real_walk else 'SIMULATION (the twin: mission + walk back + live links)'}")
    print(f"  Video / MediaMTX  : {'ON (rtsp://127.0.0.1:8554/fake)' if use_video else 'OFF (--no-video)'}")
    print(f"  Link events log   : {events_file}")
    print("-" * 68)
    if not a.real_walk:
        print("  On /panel: Search card -> 'Explore the building' or 'Search this room'.")
        print("  Link-loss walk-back card -> 'Walk back in legs', then 'Cut link' mid-mission: it pauses.")
        print("  Layers -> 'Hidden people' shows who it looks for. All of it is the simulation.")
        print("-" * 68)
    print("  Live fault-injection keys (the stand-in robot, for the drive page):")
    print("    [c] Cut / restore Watchdog UDP link")
    print("    [p] Freeze / resume Phone pose stream")
    print("    [s] Send a live phone scan (hot-reloads /panel map)")
    print("    [q] Quit cleanly")
    print("=" * 68, flush=True)

    stopping = False

    def handle_sig(_s, _f):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    try:
        if sys.stdin.isatty():
            fd = sys.stdin.fileno()
            old = termios.tcgetattr(fd)
            try:
                tty.setcbreak(fd)
                while not stopping and all(proc.poll() is None for proc in procs):
                    r, _, _ = select.select([sys.stdin], [], [], 0.25)
                    if not r:
                        continue
                    ch = os.read(fd, 1).decode(errors="ignore").lower()
                    if ch == "q":
                        break
                    elif ch == "c":
                        wd_gate.cut = not wd_gate.cut
                        print(f"[fault] Watchdog UDP link: {'CUT' if wd_gate.cut else 'RESTORED'}", flush=True)
                    elif ch == "p":
                        phone_gate.cut = not phone_gate.cut
                        print(f"[fault] Phone pose stream: {'FROZEN' if phone_gate.cut else 'RESUMED'}", flush=True)
                    elif ch == "s":
                        print("[scan] Sending generated phone scan to medbot...", flush=True)
                        threading.Thread(target=send_live_scan, args=(scan_listen_port,), daemon=True).start()
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old)
        else:
            while not stopping and all(proc.poll() is None for proc in procs):
                time.sleep(0.3)
    finally:
        print("\nStopping unified testbed...", flush=True)
        stop_all()


if __name__ == "__main__":
    main()
