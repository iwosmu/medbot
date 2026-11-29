#!/usr/bin/env python3
"""Save the pose datagrams a phone sends, to see what the wire really holds.

Listening only: this script never sends a datagram. It saves any UDP
datagram, whatever is inside, raw and with its receive time.

    python3 scripts/capture-phone-pose.py                # UDP 0.0.0.0:47800, until Ctrl-C
    python3 scripts/capture-phone-pose.py --port 47800 --seconds 120
    python3 scripts/capture-phone-pose.py --bind 192.168.2.10   # only the wifi's address

In the phone app, set the address to this laptop's (printed at the start)
and the port to --port. Phone and laptop are on the same wifi. Then walk the
phone through the scanned rooms. Hold it the way it will sit on the robot:
landscape, looking forward. Start and end on the same marked spot on the
floor, and note where on the map that spot is and which way you faced.

The file goes under nav-local/captures/ (not in git). One line is printed a
second. It understands "medbot phone pose v1" (docs/autonomy.md): one JSON
object per datagram, "p" the position in metres and "q" the rotation
[qx, qy, qz, qw] of the phone's camera in ARKit's world frame (y up). For
anything else it prints the first bytes. Two printed numbers need no axis
convention: how far the phone is from where it started, and how long its
track is. Walk a measured distance and compare.

No datagram from a real phone had been seen when this was written.

Anyone on the wifi can send to the port, so a datagram is treated as
hostile: the file stops at --max-mb (default 100 MB), at most --max-rate
datagrams a second are saved (default 500; the phone sends far fewer),
a datagram that cannot be decoded is noted and skipped, and text from a
datagram is printed with control characters made visible (\x1b), so it
cannot move the cursor or fake a line.

Standard library only, Python 3.8 or newer.
"""

import argparse
import json
import math
import socket
import sys
import time
from pathlib import Path


def out_file(directory: str, stem: str) -> Path:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    ignore = d / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")  # captures hold addresses and a device id: never in git
    return d / "{}-{}.jsonl".format(stem, time.strftime("%Y%m%d-%H%M%S"))


def my_addresses() -> list:
    """This laptop's addresses, to type into the phone. No packet is sent."""
    found = []
    for probe in ("192.0.2.1", "10.255.255.255", "192.168.2.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe, 9))  # a UDP connect only asks the OS for the route
                ip = s.getsockname()[0]
        except OSError:
            continue
        if ip not in found and not ip.startswith("127."):
            found.append(ip)
    return found


def shown(text: str) -> str:
    """text with control and format characters written as escapes (\\x1b, \\n, \\u202e)."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(text))


def numbers(v, n):
    """A list of n finite floats, or None."""
    if isinstance(v, (list, tuple)) and len(v) == n and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v):
        return [float(x) for x in v]
    return None


def read(data: bytes):
    """(position or None, rotation or None, a note to print)."""
    try:
        msg = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):  # RecursionError: nested too deep
        return None, None, "not JSON, {} bytes: {}".format(len(data), data[:32].hex())
    if not isinstance(msg, dict):
        return None, None, "JSON, but not an object"
    if msg.get("v") != 1:
        return None, None, "not phone pose v1; keys: {}".format(", ".join(sorted(map(str, msg)))[:120])
    if msg.get("t") == "hello":
        return None, None, "hello: device {} app {} rate {} mount {}".format(msg.get("device"), msg.get("app"), msg.get("rate"), msg.get("mount"))
    if msg.get("t") != "pose":
        return None, None, "v1, unknown type {!r}".format(msg.get("t"))
    position, rotation = numbers(msg.get("p"), 3), numbers(msg.get("q"), 4)
    if not (position and rotation):
        return None, None, "v1 pose with a bad p or q: {}".format(json.dumps({k: msg.get(k) for k in ("p", "q")})[:160])
    return position, rotation, "seq {} track {} map {} session {}".format(msg.get("seq"), msg.get("track"), msg.get("map"), str(msg.get("session"))[:8])


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--port", type=int, default=47800, help="UDP port the phone sends to (default: 47800)")
    p.add_argument("--bind", default="0.0.0.0", help="address to listen on (default: all)")  # listen-only recorder; the phone sends from the wifi  # nosec B104
    p.add_argument("--seconds", type=float, default=0.0, help="stop after this long (default: until Ctrl-C)")
    p.add_argument("--out-dir", default="nav-local/captures", help="where the capture file goes")
    p.add_argument("--max-mb", type=float, default=100.0, help="stop when the file reaches this many MB (default: 100)")
    p.add_argument("--max-rate", type=int, default=500, help="save at most this many datagrams a second; the rest are counted (default: 500)")
    a = p.parse_args(argv)
    max_bytes = int(a.max_mb * 1e6)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((a.bind, a.port))
    sock.settimeout(0.2)
    path = out_file(a.out_dir, "phone-pose")
    port = sock.getsockname()[1]
    print("listening on udp {}:{} (this script sends nothing); writing {}".format(a.bind, port, path))
    print("in the phone app, send to one of: {}  port {}".format(", ".join(my_addresses()) or "(no network found)", port), flush=True)

    t0 = time.monotonic()
    total = 0
    in_second = 0
    first = None  # the first position
    prev = None
    track = 0.0
    newest = (None, None, "")
    senders = set()
    next_print = t0 + 1.0
    saved_in_second = 0
    dropped = 0
    stopped = ""
    try:
        with path.open("w") as f:
            head = json.dumps({"kind": "medbot-phone-pose-capture", "version": 1, "port": port, "started_unix": time.time()}) + "\n"
            f.write(head)
            written = len(head)
            while True:
                now = time.monotonic()
                if a.seconds and now - t0 >= a.seconds:
                    break
                try:
                    data, sender = sock.recvfrom(65535)
                except socket.timeout:
                    data = None
                now = time.monotonic()
                if data is not None and saved_in_second >= a.max_rate:
                    dropped += 1  # a flood: counted, not saved, not read
                    data = None
                if data is not None:
                    record = json.dumps({"t": round(now - t0, 6), "from": "{}:{}".format(*sender), "hex": data.hex()}) + "\n"
                    if written + len(record) > max_bytes:
                        stopped = "the file reached --max-mb {:g}".format(a.max_mb)
                        break
                    f.write(record)
                    written += len(record)
                    saved_in_second += 1
                    total += 1
                    in_second += 1
                    senders.add(sender[0])
                    try:
                        newest = read(data)
                    except Exception as e:  # one bad datagram must not end the capture
                        newest = (None, None, "unreadable datagram ({}), {} bytes".format(type(e).__name__, len(data)))
                    pos = newest[0]
                    if pos:
                        if first is None:
                            first = pos
                        if prev is not None:
                            track += math.dist(pos, prev)
                        prev = pos
                if now >= next_print:
                    next_print = now + 1.0
                    pos, rot, note = newest
                    line = "{:7.1f} s  {:3d}/s".format(now - t0, in_second)
                    if in_second == 0:
                        line += "  nothing"
                    elif pos and rot:
                        line += "  p [{:+.3f}, {:+.3f}, {:+.3f}]  q [{}]  from start {:.2f} m  track {:.2f} m  {}".format(
                            pos[0], pos[1], pos[2], ", ".join("{:+.4f}".format(x) for x in rot), math.dist(pos, first), track, note)
                    else:
                        line += "  " + note
                    print(shown(line), flush=True)  # the note holds text from the datagram
                    in_second = 0
                    saved_in_second = 0
    except KeyboardInterrupt:
        pass
    elapsed = max(time.monotonic() - t0, 1e-6)
    print("\n{} datagrams in {:.1f} s ({:.1f}/s) from {} -> {}".format(total, elapsed, total / elapsed, sorted(senders) or "nobody", path))
    if dropped:
        print("{} datagrams not saved: more than --max-rate {} a second".format(dropped, a.max_rate))
    if stopped:
        print("stopped early: " + stopped, file=sys.stderr)
    if first is not None:
        print("the phone ended {:.2f} m from where it started; its track is {:.2f} m long".format(
            math.dist(prev, first), track))
    if total == 0:
        print("nothing came. Check: phone and laptop on the same wifi, the address and port in the app, the laptop's firewall.", file=sys.stderr)


if __name__ == "__main__":
    main()
