#!/usr/bin/env python3
"""medbot's phone bridge, for the robot's Jetson (docs/phone-robot-link.md).

The phone on the robot (an iPhone, the medbot app) is on a USB cable to the
Jetson. The app listens on a TCP port; this bridge connects to it through
usbmuxd (Apple's USB multiplexer, libimobiledevice's on Linux): no IP network,
no wifi, no internet. It reads the phone's state, 5 to 10 frames a second, and
passes each good frame on to the watchdog on the motion computer as one
datagram on the robot's inner network (UDP, magic "MBWDphon", port 43991).
The watchdog answers each one with its state; the bridge tells the phone what
it heard and what the watchdog does, twice a second.

    phone app (TCP 47810) <-- USB cable, usbmuxd --> this bridge --UDP 43991--> watchdog --phone-link

  * The phone is "a byte stream": --phone usbmux:PORT (the cable, through
    /var/run/usbmuxd) or --phone tcp:HOST:PORT (iproxy, the phone's USB
    hotspot, or a stand-in on the bench).
  * A frame that does not check (magic, version, length, CRC-32, JSON) is
    dropped and counted. So is one without a valid seq.
  * It connects again by itself: after the cable is pulled, the app is
    closed, or the phone has sent no good frame for --silent-s.
  * It sends the watchdog nothing of its own: when the phone is silent, the
    watchdog hears silence. It cannot start or stop anything: the watchdog
    decides, and the phone can only hold or stop (docs/phone-robot-link.md).
  * It logs counts every --log-s.

Standard library only (Python 3.6 or newer). Run it on the Jetson:

    python3 phone_bridge.py --phone usbmux:47810 --watchdog <motion computer>:43991
"""

import argparse
import json
import math
import plistlib
import select
import signal
import socket
import struct
import sys
import time
import zlib

# --- the wire between the phone and the robot: "medbot phone link v1" ---------------------

MAGIC = b"MBPL"
VERSION = 1
KIND_STATE = 1  # phone -> robot
KIND_ANSWER = 2  # robot -> phone
HEADER = struct.Struct("<4sBBH")  # magic, version, kind, body length
CRC = struct.Struct("<I")  # CRC-32 (zlib, IEEE) of header and body
MAX_BODY = 1024
INTERVIEWS = ("unknown", "none", "running", "ended")  # the index is the watchdog's number
REASONS = ("unknown", "done", "no_answer", "person_left", "operator", "error")
STATES = ("drive", "back", "wait", "probe", "listen", "hold")  # the watchdog's, by number

# --- bridge -> watchdog, on the inner network (the same as in medbot_watchdog.py) ---------
PHONE = struct.Struct("<8sBBBBfHII")
PHONE_MAGIC = b"MBWDphon"
PHONE_ACK = struct.Struct("<8sBHI")
PHONE_ACK_MAGIC = b"MBWDpack"
AGE_UNKNOWN = 0xFFFF
SINCE_UNKNOWN = 0xFFFFFFFF
WATCHDOG_PORT = 43991
APP_PORT = 47810

WATCHDOG_HEARD_S = 1.5  # the watchdog counts as heard when its last answer is this recent


def frame(kind, body):
    """One frame: header, JSON body, CRC-32 of both."""
    data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(data) > MAX_BODY:
        raise ValueError("body too long")
    head = HEADER.pack(MAGIC, VERSION, kind, len(data))
    return head + data + CRC.pack(zlib.crc32(head + data) & 0xFFFFFFFF)


class Reader:
    """Bytes in, frames out. A frame that does not check is dropped and counted (bad), and the
    reader looks for the next magic. Each failed frame counts once, and so does each run of junk
    between frames."""

    def __init__(self):
        self.buf = bytearray()
        self.good = 0
        self.bad = 0
        self._skipping = False

    def _skip(self, n):
        del self.buf[:n]
        if not self._skipping:
            self.bad += 1
            self._skipping = True

    def feed(self, data):
        """[(kind, dict)] of the whole frames in what came so far."""
        self.buf += data
        out = []
        while True:
            at = self.buf.find(MAGIC)
            if at < 0:
                if len(self.buf) > len(MAGIC) - 1:  # keep a magic that may be split across reads
                    self._skip(len(self.buf) - (len(MAGIC) - 1))
                return out
            if at > 0:
                self._skip(at)
            self._skipping = False  # at a magic: what fails from here is a frame of its own
            if len(self.buf) < HEADER.size:
                return out
            _, version, kind, n = HEADER.unpack_from(self.buf)
            if version != VERSION or n > MAX_BODY:
                self._skip(1)
                continue
            end = HEADER.size + n + CRC.size
            if len(self.buf) < end:
                return out
            (crc,) = CRC.unpack_from(self.buf, HEADER.size + n)
            if crc != zlib.crc32(bytes(self.buf[:HEADER.size + n])) & 0xFFFFFFFF:
                self._skip(1)
                continue
            body = bytes(self.buf[HEADER.size:HEADER.size + n])
            del self.buf[:end]
            try:
                obj = json.loads(body.decode("utf-8"))
            except ValueError:  # also a UnicodeDecodeError
                obj = None
            if not isinstance(obj, dict):
                self.bad += 1
                continue
            self._skipping = False
            self.good += 1
            out.append((kind, obj))


def _number(v, low=None):
    """A finite number (not a bool), at least low; else None: not known."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    if not math.isfinite(f) or (low is not None and f < low):
        return None
    return f


def read_state(obj):
    """The phone's state from a frame's body, every field checked; None: the frame is dropped
    (no valid seq). A field with a wrong value is "not known", never a guess."""
    seq = obj.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= 0xFFFFFFFF:
        return None
    interview = obj.get("interview")
    interview = interview if interview in INTERVIEWS else "unknown"
    reason = obj.get("reason") if interview == "ended" else None
    if interview == "ended" and reason not in REASONS:
        reason = "unknown"
    ahead = obj.get("ahead")
    ahead = math.inf if ahead == "clear" else _number(ahead, 0.0)
    person = obj.get("person")
    return {
        "seq": seq,
        "clock": _number(obj.get("clock")),
        "interview": interview,
        "reason": reason,
        "since": _number(obj.get("since"), 0.0),
        "ahead": ahead,  # m, inf: clear, None: not known
        "person": person if isinstance(person, bool) else None,
        "ahead_age": _number(obj.get("ahead_age"), 0.0),
    }


def to_watchdog(state):
    """The datagram for the watchdog."""
    reason = REASONS.index(state["reason"]) if state["reason"] else 0
    person = {None: 0, False: 1, True: 2}[state["person"]]
    ahead = math.nan if state["ahead"] is None else state["ahead"]
    if state["ahead"] is None or state["ahead_age"] is None:
        age = AGE_UNKNOWN
    else:
        age = min(int(round(state["ahead_age"] * 1000)), AGE_UNKNOWN - 1)
    since = SINCE_UNKNOWN if state["since"] is None else min(int(round(state["since"] * 1000)), SINCE_UNKNOWN - 1)
    return PHONE.pack(PHONE_MAGIC, 1, INTERVIEWS.index(state["interview"]), reason, person, ahead, age, since, state["seq"])


# --- the transport: a byte stream to the phone ---------------------------------------------

USBMUXD = "/var/run/usbmuxd"


def _read_exact(sock, n):
    data = b""
    while len(data) < n:
        got = sock.recv(n - len(data))
        if not got:
            raise ConnectionError("usbmuxd closed the connection")
        data += got
    return data


def _mux_ask(sock, tag, message):
    """One request to usbmuxd in its plist protocol (version 1, message 8), and its answer."""
    payload = plistlib.dumps(message, fmt=plistlib.FMT_XML)
    sock.sendall(struct.pack("<IIII", 16 + len(payload), 1, 8, tag) + payload)
    length, _, _, _ = struct.unpack("<IIII", _read_exact(sock, 16))
    if not 16 <= length <= 1 << 20:
        raise ConnectionError("usbmuxd sent a bad header")
    return plistlib.loads(_read_exact(sock, length - 16))


def _mux_socket(path, timeout):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(path)
    except OSError:
        sock.close()
        raise
    return sock


def usbmux_connect(port, udid=None, path=USBMUXD, timeout=3.0):
    """A TCP connection to port on the phone on the cable, through usbmuxd."""
    sock = _mux_socket(path, timeout)
    try:
        devices = _mux_ask(sock, 1, {"MessageType": "ListDevices", "ProgName": "medbot-phone-bridge",
                                     "ClientVersionString": "medbot-phone-bridge 1"}).get("DeviceList", [])
    finally:
        sock.close()
    usb = [d for d in devices if d.get("Properties", {}).get("ConnectionType") == "USB"
           and (udid is None or d.get("Properties", {}).get("SerialNumber") == udid)]
    if not usb:
        raise ConnectionError("no phone on the cable (usbmuxd lists %d device(s))" % len(devices))
    sock = _mux_socket(path, timeout)
    try:
        answer = _mux_ask(sock, 2, {"MessageType": "Connect", "DeviceID": usb[0]["DeviceID"], "PortNumber": socket.htons(port),
                                    "ProgName": "medbot-phone-bridge", "ClientVersionString": "medbot-phone-bridge 1"})
        if answer.get("MessageType") != "Result" or answer.get("Number") != 0:
            raise ConnectionError("the phone refused port %d (usbmuxd result %s): is the app open, in front, and the phone trusted?"
                                  % (port, answer.get("Number")))
    except Exception:
        sock.close()
        raise
    return sock  # from here on, the bytes of the app's TCP connection


def open_stream(spec, usbmuxd=USBMUXD, timeout=3.0):
    """A connected stream socket to the phone: "usbmux:PORT[:UDID]" or "tcp:HOST:PORT"."""
    kind, _, rest = spec.partition(":")
    if kind == "usbmux":
        port, _, udid = rest.partition(":")
        return usbmux_connect(int(port), udid or None, usbmuxd, timeout)
    if kind == "tcp":
        host, _, port = rest.rpartition(":")
        return socket.create_connection((host, int(port)), timeout)
    raise ValueError("--phone: usbmux:PORT or tcp:HOST:PORT, not %r" % spec)


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, file=sys.stderr, flush=True)


class Bridge:
    def __init__(self, phone, watchdog, usbmuxd=USBMUXD, silent_s=3.0, retry_s=1.0, answer_s=0.5, log_s=10.0,
                 source=None, clock=time.monotonic, opener=None):
        self.phone = phone
        self.watchdog = watchdog
        self.silent_s = silent_s
        self.retry_s = retry_s
        self.answer_s = answer_s
        self.log_s = log_s
        self.clock = clock
        self.opener = opener or (lambda: open_stream(phone, usbmuxd))
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind((source or "0.0.0.0", 0))
        self.udp.setblocking(False)
        self.stream = None
        self.reader = None
        self.connected_at = None
        self.last_good = None  # the last good frame from the phone
        self.next_try = 0.0
        self.next_answer = 0.0
        self.next_log = clock() + log_s
        self.why_not = None  # the last reason a connect failed: logged once
        self.seq = None  # the newest seq heard
        self.heard = []  # when good frames came, for "heard in the last second"
        self.frames = 0  # good frames, all connections
        self.bad = 0  # dropped frames, all connections
        self.sent = 0  # datagrams to the watchdog
        self.acks = 0
        self.acked_at = None
        self.wd_state = None  # the watchdog's state number (low byte) and leg
        self.wd_leg = 0
        self.connects = 0

    # -- the phone side --
    def _connect(self, now):
        try:
            sock = self.opener()
        except (OSError, ValueError) as e:
            why = str(e) or e.__class__.__name__
            if why != self.why_not:
                log("phone: cannot connect (%s); trying every %.0f s" % (why, self.retry_s))
                self.why_not = why
            self.next_try = now + self.retry_s
            return
        sock.settimeout(1.0)  # a send that blocks this long: the phone is gone
        self.stream, self.reader = sock, Reader()
        self.connected_at, self.last_good = now, None
        self.next_answer = now
        self.why_not = None
        self.connects += 1
        log("phone: connected (%s), connection %d" % (self.phone, self.connects))

    def _close(self, now, why):
        log("phone: %s; connecting again" % why)
        try:
            self.stream.close()
        except OSError:
            pass
        self.bad += self.reader.bad
        self.stream = self.reader = None
        self.next_try = now + self.retry_s

    def _from_phone(self, now):
        try:
            data = self.stream.recv(4096)
        except (socket.timeout, BlockingIOError):
            return
        except OSError as e:
            self._close(now, "the stream broke (%s)" % e)
            return
        if not data:
            self._close(now, "the phone closed the stream")
            return
        for kind, obj in self.reader.feed(data):
            if kind != KIND_STATE:
                continue  # another kind: not for the bridge
            state = read_state(obj)
            if state is None:
                self.reader.bad += 1
                continue
            first = self.last_good is None
            self.last_good = now
            self.frames += 1
            self.seq = state["seq"]
            self.heard.append(now)
            try:
                self.udp.sendto(to_watchdog(state), self.watchdog)
                self.sent += 1
            except OSError as e:
                log("watchdog: cannot send (%s)" % e)
            if first:
                log("phone: first good frame, interview %s" % state["interview"])
                self.next_answer = now

    def answer(self, now):
        """What the bridge heard, and what the watchdog does: for the phone's screen."""
        while self.heard and now - self.heard[0] > 1.0:
            self.heard.pop(0)
        heard_wd = self.acked_at is not None and now - self.acked_at < WATCHDOG_HEARD_S
        state = STATES[self.wd_state] if heard_wd and self.wd_state is not None and self.wd_state < len(STATES) else "unknown"
        return {"seq": self.seq, "heard": len(self.heard), "bad": self.bad + (self.reader.bad if self.reader else 0),
                "watchdog": "hears" if heard_wd else "silent", "state": state, "leg": self.wd_leg if heard_wd else 0}

    def _to_phone(self, now):
        try:
            self.stream.sendall(frame(KIND_ANSWER, self.answer(now)))
        except OSError as e:
            self._close(now, "cannot send the answer (%s)" % e)
            return
        self.next_answer = now + self.answer_s

    # -- the watchdog side --
    def _from_watchdog(self):
        while True:
            try:
                data, sender = self.udp.recvfrom(64)
            except (BlockingIOError, InterruptedError):
                return False
            except OSError:
                return False  # e.g. port unreachable: the watchdog does not run
            if sender[0] != self.watchdog[0] or len(data) != PHONE_ACK.size:
                continue
            magic, _, state, _ = PHONE_ACK.unpack(data)
            if magic != PHONE_ACK_MAGIC:
                continue
            changed = (state & 0xFF, state >> 8) != (self.wd_state, self.wd_leg)
            if self.acked_at is None or self.clock() - self.acked_at >= WATCHDOG_HEARD_S:
                log("watchdog: heard")
            self.acked_at = self.clock()
            self.acks += 1
            self.wd_state, self.wd_leg = state & 0xFF, state >> 8
            if changed and self.stream is not None:
                self.next_answer = 0.0  # tell the phone at once

    def step(self, timeout=0.05):
        now = self.clock()
        if self.stream is None and now >= self.next_try:
            self._connect(now)
        socks = [self.udp] + ([self.stream] if self.stream is not None else [])
        ready, _, _ = select.select(socks, [], [], timeout)
        now = self.clock()
        if self.udp in ready:
            self._from_watchdog()
        if self.stream is not None and self.stream in ready:
            self._from_phone(now)
        if self.stream is not None:
            since = self.last_good if self.last_good is not None else self.connected_at
            if now - since > self.silent_s:
                self._close(now, "no good frame for %.0f s" % self.silent_s)
            elif now >= self.next_answer:
                self._to_phone(now)
        if now >= self.next_log:
            self.next_log = now + self.log_s
            log("counts: phone %s, %d good frames, %d dropped, seq %s; to the watchdog %d, answers %d, watchdog %s"
                % ("connected" if self.stream is not None else "not connected", self.frames, self.bad + (self.reader.bad if self.reader else 0),
                   self.seq, self.sent, self.acks, self.answer(now)["state"]))

    def serve(self, should_run=lambda: True):
        log("phone %s, watchdog %s:%d" % ((self.phone,) + tuple(self.watchdog)))
        while should_run():
            self.step()

    def close(self):
        if self.stream is not None:
            self.stream.close()
        self.udp.close()


def host_port(text, default=None):
    host, _, port = text.rpartition(":")
    if not host:
        if default is None:
            raise ValueError(text)
        return text, default
    return host, int(port)


def options(argv=None):
    p = argparse.ArgumentParser(description="Pass the phone's state (USB cable) on to medbot's watchdog.")
    p.add_argument("--phone", default="usbmux:%d" % APP_PORT, help="usbmux:PORT[:UDID] (the cable) or tcp:HOST:PORT (iproxy, the USB hotspot, a stand-in)")
    p.add_argument("--watchdog", required=True, metavar="HOST:PORT", help="the watchdog's --phone-link address (port %d)" % WATCHDOG_PORT)
    p.add_argument("--usbmuxd", default=USBMUXD, help="usbmuxd's socket")
    p.add_argument("--source", metavar="HOST", help="send to the watchdog from this address (the inner network's)")
    p.add_argument("--silent-s", type=float, default=3.0, help="no good frame for this long: connect again")
    p.add_argument("--retry-s", type=float, default=1.0, help="between two tries to connect")
    p.add_argument("--log-s", type=float, default=10.0, help="log the counts this often")
    a = p.parse_args(argv)
    if not a.phone.startswith(("usbmux:", "tcp:")):
        p.error("--phone: usbmux:PORT or tcp:HOST:PORT")
    return a


def main(argv=None):
    a = options(argv)
    bridge = Bridge(a.phone, host_port(a.watchdog, WATCHDOG_PORT), a.usbmuxd, a.silent_s, a.retry_s, log_s=a.log_s, source=a.source)
    running = [True]

    def finish(signum, _frame):
        running[0] = False

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    try:
        bridge.serve(lambda: running[0])
    finally:
        bridge.close()


if __name__ == "__main__":
    main()
