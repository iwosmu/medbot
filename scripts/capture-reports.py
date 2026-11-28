#!/usr/bin/env python3
"""Save the robot's own report datagrams, to check medbot's decoder against the real thing.

Listening only: this script never sends a datagram.

The Lite3's controller sends its reports (state, joints, IMU, the pad's
sticks) over UDP to one address from its own configuration. On Cerber that
is 192.168.5.100:43897 today, the second computer inside the robot. So this
script hears something only on a machine the reports reach: after the
controller's target is changed, or behind onboard/medbot_reports.py.

    python3 scripts/capture-reports.py                 # UDP 0.0.0.0:43897, until Ctrl-C
    python3 scripts/capture-reports.py --seconds 30    # stop by itself

It writes every datagram, raw, with its receive time to a file under
nav-local/captures/ (not in git). Every second it prints how many datagrams
came, by size and code. Walk the robot a known distance and turn it a known
angle while it runs: the file then answers the open questions in
docs/autonomy.md.

Standard library only, Python 3.8 or newer, so it also runs on the robot's
own computer. The decoded line is UNVERIFIED: the layout comes from the
vendor's public header (DeepRoboticsLab/Lite3_ROS, protocol.hpp), and no
datagram from Cerber had been seen when this was written.
"""

import argparse
import json
import socket
import struct
import sys
import time
from collections import Counter
from pathlib import Path

HEADER = struct.Struct("<iii")  # code, size, cons_code
# RobotStateReceived as clang lays out the vendor's header: 220 bytes. UNVERIFIED on the wire.
STATE = struct.Struct("<3i 3i4x 18d I?3x I i d i??2x 2d")
KNOWN = {(220, 2305): "robot state", (108, 2306): "joints", (60, 2309): "pad sticks", (52, 0x010901): "imu"}


def out_file(directory: str, stem: str) -> Path:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    ignore = d / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")  # captures hold the robot's addresses: never in git
    return d / "{}-{}.jsonl".format(stem, time.strftime("%Y%m%d-%H%M%S"))


def describe(data: bytes) -> str:
    if len(data) != STATE.size:
        return ""
    v = STATE.unpack(data)
    if v[0] != 2305:
        return ""
    rpy, pos, vel_body = v[6:9], v[15:18], v[21:24]
    return ("   state (UNVERIFIED layout): basic={} gait={} motion={} pos_world=({:+.3f}, {:+.3f}, {:+.3f}) "
            "yaw={:+.2f} vel_body=({:+.3f}, {:+.3f}) battery={:.1f}").format(
                v[3], v[4], v[27], pos[0], pos[1], pos[2], rpy[2], vel_body[0], vel_body[1], v[28])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--bind", default="0.0.0.0", help="address to listen on (default: all)")  # listen-only recorder; the robot sends from the wifi  # nosec B104
    p.add_argument("--port", type=int, default=43897, help="UDP port (default: 43897, the vendor's)")
    p.add_argument("--seconds", type=float, default=0.0, help="stop after this long (default: until Ctrl-C)")
    p.add_argument("--out-dir", default="nav-local/captures", help="where the capture file goes")
    a = p.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((a.bind, a.port))
    sock.settimeout(0.2)
    path = out_file(a.out_dir, "reports")
    print("listening on udp {}:{} (this script sends nothing); writing {}".format(a.bind, sock.getsockname()[1], path), flush=True)

    t0 = time.monotonic()
    total = Counter()
    second = Counter()
    fields = {}
    last_state = b""
    next_print = t0 + 1.0
    try:
        with path.open("w") as f:
            f.write(json.dumps({"kind": "medbot-report-capture", "version": 1, "port": a.port, "started_unix": time.time()}) + "\n")
            while True:
                now = time.monotonic()
                if a.seconds and now - t0 >= a.seconds:
                    break
                try:
                    data, sender = sock.recvfrom(4096)
                except socket.timeout:
                    data = None
                now = time.monotonic()
                if data is not None:
                    f.write(json.dumps({"t": round(now - t0, 6), "from": "{}:{}".format(*sender), "hex": data.hex()}) + "\n")
                    code, size, cons = HEADER.unpack_from(data) if len(data) >= HEADER.size else (None, None, None)
                    key = (len(data), code)
                    total[key] += 1
                    second[key] += 1
                    fields[key] = (size, cons)
                    if key == (220, 2305):
                        last_state = data
                if now >= next_print:
                    next_print = now + 1.0
                    if not second:
                        print("{:7.1f} s  nothing".format(now - t0), flush=True)
                    for (length, code), n in sorted(second.items(), key=lambda kv: -kv[1]):
                        size, cons = fields[(length, code)]
                        code_text = "none" if code is None else "{} (0x{:x})".format(code, code & 0xFFFFFFFF)
                        print("{:7.1f} s  {:4d}/s  {:4d} bytes  code {}  size field {}  type field {}  {}".format(
                            now - t0, n, length, code_text, size, cons, KNOWN.get((length, code), "NOT in the vendor's header")), flush=True)
                    if last_state:
                        print(describe(last_state), flush=True)
                        last_state = b""
                    second.clear()
    except KeyboardInterrupt:
        pass
    elapsed = max(time.monotonic() - t0, 1e-6)
    print("\n{} datagrams in {:.1f} s -> {}".format(sum(total.values()), elapsed, path))
    for (length, code), n in sorted(total.items(), key=lambda kv: -kv[1]):
        print("  {:6d}  {:6.1f}/s  {:4d} bytes  code {}  {}".format(n, n / elapsed, length, code, KNOWN.get((length, code), "NOT in the vendor's header")))
    if not total:
        print("  nothing came. The reports go to one address only: see docs/autonomy.md.", file=sys.stderr)


if __name__ == "__main__":
    main()
