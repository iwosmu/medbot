#!/usr/bin/env python3
"""A stand-in for Cerber on this laptop, to try medbot with the robot off.

It does two things:
  * listens on UDP 127.0.0.1:43893 and prints every command, decoded;
  * publishes a moving test picture (ffmpeg testsrc, H.264) to medbot's
    MediaMTX at rtsp://127.0.0.1:8554/fake.

    uv run medbot --host 127.0.0.1 --camera rtsp://127.0.0.1:8554/fake   # terminal 1
    uv run scripts/fake-robot.py                                         # terminal 2

The test picture goes into medbot's MediaMTX, so it appears once medbot runs.

With --floor it is also the robot's computer: it runs the real watchdog, with
the walk back on, and a simulated robot on a floor where the link ends
--edge metres ahead. Walk out of the coverage from the medbot page and watch
what the robot does, on http://127.0.0.1:8001.

    uv run scripts/fake-robot.py --floor                                                          # terminal 1
    uv run medbot --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake   # terminal 2
"""

import argparse
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time

NAMES = {320: "vx", 325: "vy", 321: "yaw(-)"}
SIMPLE = {0x21010202: "STAND/SIT", 0x21010C03: "auto-mode", 0x21010C02: "MANUAL-MODE", 0x21040001: "heartbeat"}


def decode(d: bytes) -> str:
    if len(d) == 20:
        code, size, kind, value = struct.unpack("<iiid", d)
        return f"{NAMES.get(code, code)}={value:+.3f}"
    if len(d) == 12:
        code, value, _ = struct.unpack("<III", d)
        return f"{SIMPLE.get(code, hex(code))}" + (f"#{value}" if code == 0x21040001 else "")
    return f"?{d.hex()}"


def camera() -> None:
    """Publish the test picture, and again whenever ffmpeg ends (medbot not up yet, or restarted)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("no ffmpeg on PATH: commands only, no picture", file=sys.stderr)
        return
    while True:
        subprocess.run([
            ffmpeg, "-loglevel", "error", "-re", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-pix_fmt", "yuv420p",
            "-profile:v", "baseline", "-bf", "0", "-g", "30",
            "-f", "rtsp", "-rtsp_transport", "tcp", "rtsp://127.0.0.1:8554/fake",
        ], stderr=subprocess.DEVNULL)  # fmt: skip
        time.sleep(1.0)


def main() -> None:
    p = argparse.ArgumentParser(description="A stand-in for Cerber on this laptop.")
    p.add_argument("--floor", action="store_true", help="also run the watchdog and a simulated floor with a coverage edge")
    p.add_argument("--edge", type=float, default=2.0, help="with --floor: the link ends this many metres ahead")
    p.add_argument("--strip", type=float, default=0.0, help="with --floor: only a strip this wide is dead, coverage again behind it")
    p.add_argument("--pause-ms", type=int, default=2000, help="with --floor: silence after the stop before the walk back")
    a = p.parse_args()

    threading.Thread(target=camera, daemon=True).start()
    if a.floor:
        from medbot.floor import run_floor

        t0 = time.monotonic()
        print("fake Cerber on a floor: start medbot with --relay 127.0.0.1:43990. Picture to rtsp://127.0.0.1:8554/fake", flush=True)
        run_floor(("127.0.0.1", 43990), a.edge, a.strip, pause_s=a.pause_ms / 1000,
                  on_frame=lambda d: print(f"{time.monotonic() - t0:8.3f}  {decode(d)}", flush=True))  # fmt: skip
        return

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 43893))
    print("fake Cerber: commands on udp 127.0.0.1:43893, picture to rtsp://127.0.0.1:8554/fake", flush=True)
    t0 = time.monotonic()
    try:
        while True:
            data, _ = sock.recvfrom(64)
            print(f"{time.monotonic() - t0:8.3f}  {decode(data)}", flush=True)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
