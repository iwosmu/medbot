#!/usr/bin/env python3
"""A stand-in for the medbot app's side of the phone-robot link (docs/phone-robot-link.md).

It is what the app will be: a TCP server (the app's port 47810) that sends the
phone's state, "medbot phone link v1", 10 times a second, and reads the
robot's answers. Connect onboard/phone_bridge.py to it with --phone tcp:HOST:PORT.

    python3 onboard/medbot_watchdog.py --insecure-no-key --listen 127.0.0.1:43996 --controller 127.0.0.1:43998 \
        --walk-back --phone-link 127.0.0.1:43997                                  # the watchdog
    python3 onboard/phone_bridge.py --phone tcp:127.0.0.1:8310 --watchdog 127.0.0.1:43997
    uv run scripts/fake-phone-link.py --listen 127.0.0.1:8310                     # this

Then type, one per line (or give them with --script "SECONDS:COMMAND;..."):

    running                 an interview runs
    ended [REASON]          it ended: done, no_answer, person_left, operator, error
    none | unknown          no interview | not known
    ahead M | clear | unknown    the nearest thing ahead, in metres
    person yes | no | unknown
    silent | talk           stop sending (the connection stays) | send again
    junk                    send bytes that are not a frame
    close                   close the connection (the bridge connects again)
    quit

Every answer that differs from the last one is printed: "robot: heard 10/s, watchdog hears, hold, leg 0".
Standard library only.
"""

import argparse
import importlib.util
import select
import socket
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("phone_bridge", HERE.parent / "onboard" / "phone_bridge.py")
wire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wire)


class FakePhone:
    def __init__(self, interview="none", ahead="unknown", rate=10.0):
        self.started = time.monotonic()
        self.seq = 0
        self.interview, self.reason, self.changed_at = interview, None, time.monotonic()
        self.ahead = ahead  # a number, "clear" or "unknown"
        self.person = None
        self.talking = True
        self.period = 1.0 / rate
        self.last_answer = None
        self.answers = 0

    def body(self):
        now = time.monotonic()
        known = self.ahead != "unknown"
        body = {"seq": self.seq, "clock": round(now - self.started, 3), "interview": self.interview,
                "since": round(now - self.changed_at, 3), "ahead": self.ahead, "person": self.person,
                "ahead_age": 0.05 if known else None}
        if self.interview == "ended":
            body["reason"] = self.reason or "unknown"
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        return body

    def command(self, line, conn):
        """One command; returns (quit, close)."""
        words = line.split()
        if not words:
            return False, False
        word, rest = words[0], words[1:]
        if word in ("running", "none", "unknown"):
            self.interview, self.reason, self.changed_at = word, None, time.monotonic()
        elif word == "ended":
            self.interview, self.reason, self.changed_at = "ended", (rest[0] if rest else "done"), time.monotonic()
        elif word == "ahead" and rest:
            self.ahead = rest[0] if rest[0] in ("clear", "unknown") else float(rest[0])
        elif word == "person" and rest:
            self.person = {"yes": True, "no": False}.get(rest[0])
        elif word in ("silent", "talk"):
            self.talking = word == "talk"
        elif word == "junk" and conn is not None:
            conn.sendall(b"not a frame at all MBPL\x01\x01\xff\xff junk")
        elif word == "close":
            return False, True
        elif word == "quit":
            return True, True
        else:
            say("? %s" % line.strip())
            return False, False
        say("phone: %s" % line.strip())
        return False, False


def say(text):
    print("%8.3f  %s" % (time.monotonic() - T0, text), flush=True)


T0 = time.monotonic()


def host_port(text):
    host, _, port = text.rpartition(":")
    return host, int(port)


def main(argv=None):
    p = argparse.ArgumentParser(description="A stand-in for the app's end of the phone-robot link.")
    p.add_argument("--listen", default="127.0.0.1:47810", help="the app's TCP port")
    p.add_argument("--rate", type=float, default=10.0, help="frames a second (the app: 5 to 10)")
    p.add_argument("--interview", default="none", choices=("none", "running", "ended", "unknown"))
    p.add_argument("--ahead", default="unknown", help="metres, clear or unknown")
    p.add_argument("--script", default="", help='timed commands, e.g. "0:running;12:ended done"')
    a = p.parse_args(argv)
    ahead = a.ahead if a.ahead in ("clear", "unknown") else float(a.ahead)
    phone = FakePhone(a.interview, ahead, a.rate)
    script = []
    for item in filter(None, a.script.split(";")):
        at, _, cmd = item.partition(":")
        script.append((float(at), cmd))
    script.sort()
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(host_port(a.listen))
    server.listen(1)
    say("fake phone: listening on %s, %.0f frames a second" % (a.listen, a.rate))
    conn, reader, next_frame = None, None, 0.0
    stdin_open = True
    while True:
        socks = [server] + ([conn] if conn else []) + ([sys.stdin] if stdin_open else [])
        ready, _, _ = select.select(socks, [], [], 0.01)
        lines = []
        if server in ready:
            new, peer = server.accept()
            if conn is not None:
                conn.close()  # one connection at a time: the new one replaces the old
            conn, reader = new, wire.Reader()
            say("phone: the robot connected from %s:%d" % peer)
        if conn is not None and conn in ready:
            try:
                data = conn.recv(4096)
            except OSError:
                data = b""
            if not data:
                say("phone: the robot closed the connection")
                conn.close()
                conn = None
            else:
                for kind, obj in reader.feed(data):
                    if kind != wire.KIND_ANSWER:
                        continue
                    phone.answers += 1
                    shown = (obj.get("heard", 0) > 0, obj.get("watchdog"), obj.get("state"), obj.get("leg"))
                    if shown != phone.last_answer:
                        phone.last_answer = shown
                        say("robot: heard %s/s, watchdog %s, %s, leg %s" % (obj.get("heard"), obj.get("watchdog"), obj.get("state"), obj.get("leg")))
        if stdin_open and sys.stdin in ready:
            line = sys.stdin.readline()
            if not line:
                stdin_open = False
            else:
                lines.append(line)
        while script and time.monotonic() - T0 >= script[0][0]:
            lines.append(script.pop(0)[1])
        for line in lines:
            stop, close = phone.command(line, conn)
            if close and conn is not None:
                conn.close()
                conn = None
                say("phone: closed the connection")
            if stop:
                server.close()
                return
        now = time.monotonic()
        if conn is not None and phone.talking and now >= next_frame:
            next_frame = now + phone.period
            try:
                conn.sendall(wire.frame(wire.KIND_STATE, phone.body()))
            except OSError as e:
                say("phone: cannot send (%s)" % e)
                conn.close()
                conn = None


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
