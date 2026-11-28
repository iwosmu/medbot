"""The report relay against other senders on the robot's wifi."""

import socket

import time

from test_nav_relay import drain, make, mr, pump, udp


class Flood:
    """A subscribe socket that always has another datagram: a flood that never ends."""

    def __init__(self, real):
        self.real, self.reads = real, 0

    def fileno(self):
        return self.real.fileno()

    def recvfrom(self, n):
        self.reads += 1
        if self.reads > 10_000:
            raise AssertionError("the relay kept reading the subscribe port and never served the reports")
        return mr.SUBSCRIBE, ("127.0.0.1", 9)

    def close(self):
        self.real.close()


def test_a_subscribe_flood_cannot_starve_the_vendors_copy():
    old, controller = udp(), udp()
    relay, listen = make(old)
    poke = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    poke.sendto(b"x", relay.sub.getsockname())  # the real socket is readable, so select returns it
    relay.sub = Flood(relay.sub)
    controller.sendto(b"report", listen)
    time.sleep(0.05)  # both sockets readable before the step
    relay.step(0.05)  # one step: before the fix it never came back from the subscribe port
    assert drain(old) == [b"report"]
    assert relay.sub.reads <= mr.SUBSCRIBE_READS
    relay.close()
    poke.close()
