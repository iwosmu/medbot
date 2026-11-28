#!/usr/bin/env python3
"""A stand-in for Cerber on this laptop, to try medbot with the robot off.

It does two things:
  * listens on UDP 127.0.0.1:43893 and prints every command, decoded;
  * publishes a moving test picture (ffmpeg testsrc, H.264) to medbot's
    MediaMTX at rtsp://127.0.0.1:8554/fake.

    uv run medbot --host 127.0.0.1 --camera rtsp://127.0.0.1:8554/fake   # terminal 1
    uv run scripts/fake-robot.py                                         # terminal 2

The test picture goes into medbot's MediaMTX, so it appears once medbot runs.

    uv run scripts/fake-robot.py --video clip.mp4

sends a video file as the camera, again and again, in place of the test
picture: for the spotter (medbot --spot), which needs a person to find.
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


def camera(video: str | None) -> None:
    """Publish the test picture or the video file, and again whenever ffmpeg ends (medbot not up yet, or restarted)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("no ffmpeg on PATH: commands only, no picture", file=sys.stderr)
        return
    picture = ["-stream_loop", "-1", "-re", "-i", video, "-an", "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:-1:-1"] if video \
        else ["-re", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30"]  # fmt: skip
    while True:
        subprocess.run([
            ffmpeg, "-loglevel", "error", *picture,
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-pix_fmt", "yuv420p",
            "-profile:v", "baseline", "-bf", "0", "-g", "30",
            "-f", "rtsp", "-rtsp_transport", "tcp", "rtsp://127.0.0.1:8554/fake",
        ], stderr=subprocess.DEVNULL)  # fmt: skip
        time.sleep(1.0)


def main() -> None:
    p = argparse.ArgumentParser(description="A stand-in for Cerber on this laptop.")
    p.add_argument("--video", help="a video file to send as the camera, in place of the test picture")
    a = p.parse_args()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 43893))
    threading.Thread(target=camera, args=(a.video,), daemon=True).start()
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
