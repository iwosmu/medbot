#!/usr/bin/env python3
"""Pass the robot's own reports on to the laptop, and keep the vendor's copy going.

The Lite3's controller sends its reports (state, joints, IMU, pad sticks) to
ONE address from its network.toml. On Cerber that is 192.168.5.100:43897,
the second computer. The plan (docs/autonomy.md, needs the user's go-ahead):
change one line, the controller's target address, to 127.0.0.1 (the port
stays 43897) and run this relay there. It sends
every datagram on, unchanged:

  1. to the old target, always and first, so the vendor's software on the
     second computer keeps working;
  2. to the laptop, when there is one.

    python3 medbot_reports.py --laptop 192.168.2.50:43897     # a fixed laptop
    python3 medbot_reports.py                                 # the laptop subscribes

Without --laptop, the laptop is whoever sent the 8 bytes "MBRPsub1" to the
subscribe port (default 43899) when nobody else was subscribed. With
--subscribe-from, only those addresses may subscribe. Each step reads at most
SUBSCRIBE_READS subscribe datagrams, so a flood cannot starve the reports. Reports go
back to that sender's address and port. It must ask again every few
seconds: after --subscribe-timeout (default 5 s) of silence the relay
forgets it, and only then can another address take its place.

The copy to the old target never waits for the laptop: each target has its
own non-blocking socket, the old target is written first, and an error on
the laptop's socket (laptop gone, wifi down) is counted and nothing more.

This relay sends reports only. It never sends a command to the controller.
The reports are not secret from anyone on the robot's wifi: whoever sends
the subscribe bytes gets them.

Standard library only, Python 3.8, a normal user. It installs nothing.
Tested on a laptop over loopback only; NOT yet run on the robot.
"""

import argparse
import ipaddress
import select
import socket
import sys
import time

SUBSCRIBE = b"MBRPsub1"
# Subscribe datagrams read in one step at most: a flood on that port cannot starve the vendor's copy.
SUBSCRIBE_READS = 64


def networks(text):
    """--subscribe-from: IPv4 addresses or networks, comma-separated."""
    return tuple(ipaddress.IPv4Network(part.strip(), strict=False) for part in text.split(",") if part.strip())


def address(text):
    host, _, port = text.rpartition(":")
    return (host, int(port))


class Relay:
    def __init__(self, listen, forward, laptop=None, subscribe=None, subscribe_timeout=5.0, subscribe_from=None):
        self.rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.rx.bind(listen)
        self.rx.setblocking(False)
        self.forward = forward
        self.to_old = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.to_old.setblocking(False)
        self.fixed_laptop = laptop
        self.laptop = laptop
        self.laptop_at = None  # when the subscriber last asked
        self.subscribe_timeout = subscribe_timeout
        # Replies to a subscriber leave from the subscribe socket, so they get back through NAT and firewalls.
        self.sub = None
        if laptop is None and subscribe is not None:
            self.sub = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.sub.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.sub.bind(subscribe)
            self.sub.setblocking(False)
        self.to_laptop = self.sub or socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.to_laptop.setblocking(False)
        self.received = self.sent_old = self.sent_laptop = self.failed_old = self.failed_laptop = 0
        self.refused_subscribers = 0  # another address asked while the laptop was still subscribed
        self.subscribe_from = tuple(subscribe_from) if subscribe_from else None  # None: any address
        self.strangers = 0  # subscribe datagrams from outside --subscribe-from

    def step(self, timeout):
        """Wait up to `timeout` and pass on everything that came."""
        socks = [self.rx] + ([self.sub] if self.sub is not None else [])
        ready, _, _ = select.select(socks, [], [], timeout)
        now = time.monotonic()
        if self.sub is not None and self.sub in ready:
            self._subscribers(now)
        if self.fixed_laptop is None and self.laptop is not None and now - self.laptop_at > self.subscribe_timeout:
            self.laptop = None  # it stopped asking
        if self.rx in ready:
            for _ in range(256):  # then look at the subscribe socket again
                try:
                    data = self.rx.recv(4096)
                except (BlockingIOError, InterruptedError):
                    break
                except OSError:
                    break
                self.received += 1
                try:  # the vendor's copy first, whatever happens to the laptop's
                    self.to_old.sendto(data, self.forward)
                    self.sent_old += 1
                except OSError:
                    self.failed_old += 1  # e.g. the second computer is off: go on, try the next one
                if self.laptop is not None:
                    try:
                        self.to_laptop.sendto(data, self.laptop)
                        self.sent_laptop += 1
                    except OSError:
                        self.failed_laptop += 1

    def _subscribers(self, now):
        for _ in range(SUBSCRIBE_READS):
            try:
                data, sender = self.sub.recvfrom(64)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                continue  # an ICMP error from an earlier send to a laptop that left
            if data != SUBSCRIBE:
                continue
            if self.subscribe_from is not None and not self._allowed(sender):
                self.strangers += 1
                continue
            if self.laptop is not None and sender != self.laptop and now - self.laptop_at <= self.subscribe_timeout:
                self.refused_subscribers += 1  # the laptop still asks: nobody else takes its reports
                continue
            self.laptop, self.laptop_at = sender, now

    def _allowed(self, sender):
        try:
            ip = ipaddress.IPv4Address(sender[0])
        except ValueError:
            return False
        return any(ip in net for net in self.subscribe_from)

    def close(self):
        for s in {self.rx, self.to_old, self.to_laptop}:
            s.close()


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--listen", default="127.0.0.1:43897", help="where the controller sends its reports now")
    p.add_argument("--forward", default="192.168.5.100:43897", help="the old target: gets every datagram, always")
    p.add_argument("--laptop", default=None, help="HOST:PORT of the laptop; without it the laptop subscribes")
    p.add_argument("--subscribe", default="0.0.0.0:43899", help="where a laptop asks for the reports")
    p.add_argument("--subscribe-from", default=None, metavar="ADDRESSES",
                   help="only these IPv4 addresses or networks may subscribe, comma-separated (e.g. the Jetson's inner "
                        "address for the Tailscale path); default: any address, as before")
    p.add_argument("--subscribe-timeout", type=float, default=5.0, help="forget a subscriber after this many silent seconds")
    p.add_argument("--stats-every", type=float, default=10.0, help="print the counters this often, 0 for never")
    a = p.parse_args()
    allowed = None
    if a.subscribe_from is not None:
        try:
            allowed = networks(a.subscribe_from)
        except ValueError:
            p.error("--subscribe-from takes IPv4 addresses or networks: %r" % a.subscribe_from)
        if not allowed:
            p.error("--subscribe-from is empty: leave it out to allow any address")
    relay = Relay(address(a.listen), address(a.forward), address(a.laptop) if a.laptop else None,
                  address(a.subscribe), a.subscribe_timeout, allowed)
    print("medbot_reports: {} -> {} and {}".format(
        a.listen, a.forward, a.laptop or "whoever subscribes on udp {}".format(a.subscribe)), flush=True)
    next_stats = time.monotonic() + a.stats_every
    try:
        while True:
            relay.step(0.5)
            if a.stats_every and time.monotonic() >= next_stats:
                next_stats += a.stats_every
                print("received {}  to old target {} (failed {})  to laptop {} (failed {})  laptop {}".format(
                    relay.received, relay.sent_old, relay.failed_old, relay.sent_laptop, relay.failed_laptop,
                    "{}:{}".format(*relay.laptop) if relay.laptop else "none"), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        relay.close()


if __name__ == "__main__":
    sys.exit(main())
