"""The report relay against other senders on the robot's wifi."""

import socket

import time

from test_nav_relay import drain, make, mr, pump, udp


def test_a_stranger_cannot_take_the_reports_from_a_subscribed_laptop():
    old, laptop, stranger, controller = udp(), udp(), udp(), udp()
    relay, listen = make(old, subscribe_timeout=0.5)
    sub = relay.sub.getsockname()
    laptop.sendto(mr.SUBSCRIBE, sub)
    pump(relay)
    stranger.sendto(mr.SUBSCRIBE, sub)  # before the fix the last one to ask won
    pump(relay)
    controller.sendto(b"report", listen)
    pump(relay)
    assert drain(laptop) == [b"report"] and drain(stranger) == []
    assert relay.refused_subscribers == 1
    relay.close()


def test_with_subscribe_from_a_stranger_cannot_subscribe():
    old, laptop, stranger, controller = udp(), udp(), udp(), udp()
    relay, listen = make(old)
    relay.subscribe_from = mr.networks("192.0.2.0/24")  # loopback is not in it
    sub = relay.sub.getsockname()
    stranger.sendto(mr.SUBSCRIBE, sub)
    pump(relay)
    controller.sendto(b"report", listen)
    pump(relay)
    assert drain(stranger) == [] and relay.laptop is None and relay.strangers == 1
    relay.subscribe_from = mr.networks("127.0.0.0/8")
    laptop.sendto(mr.SUBSCRIBE, sub)
    pump(relay)
    controller.sendto(b"report", listen)
    pump(relay)
    assert drain(laptop) == [b"report"]
    relay.close()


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
