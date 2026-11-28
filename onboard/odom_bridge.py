#!/usr/bin/env python3
"""medbot's odometry bridge, for the robot's Jetson: the leg odometry to the watchdog (issues #11, #14).

The robot's own leg odometry is ROS 2 on the Jetson; the watchdog runs on the motion computer,
which has no ROS. This bridge subscribes to it and passes the pose on to the watchdog, as small
datagrams on the robot's inner network (UDP, magic "MBWDodom", port 43992), 25 a second:

    /leg_odom2 (+ /imu/data) --ROS 2--> this bridge --UDP 43992--> watchdog --odom-link

  * It only subscribes: /leg_odom2 (nav_msgs/Odometry, odom -> base_link) and /imu/data
    (sensor_msgs/Imu). It publishes nothing, calls no service, writes no file.
  * One datagram (56 bytes, little-endian): magic, version 1, flags, 0, seq, the odometry's
    stamp in s, x, y, z, yaw. Positions are the odom frame's, in m; yaw in rad, to the left.
  * The yaw is /leg_odom2's (--yaw odom, default). With --yaw imu it is /imu/data's, turned into
    the odom frame by the difference of the two at the first pair (flag 1). Which one is better
    on Cerber is not known: see onboard/README.md.
  * It sends only what is new: a datagram goes out only when /leg_odom2 sent a message since the
    last one. When the odometry stops, the watchdog hears silence and does not use it.
  * It logs counts every --log-s: messages, datagrams, the age of the newest stamp on this
    clock (the latency, when the two clocks agree) and jumps of the pose (a reset of the frame).

Run it with the robot's ROS 2 environment sourced (onboard/README.md):

    python3 -u odom_bridge.py --watchdog <motion computer's inner address>:43992

This file has not run on the robot. Its ROS side is jetson_odom_reader.py's, which has.
"""

import argparse
import math
import socket
import struct
import sys
import time

# --- bridge -> watchdog, on the inner network (the same as in medbot_watchdog.py) ---------
ODOM = struct.Struct("<8sBBHIddddd")
ODOM_MAGIC = b"MBWDodom"
ODOM_YAW_IMU = 1
WATCHDOG_PORT = 43992
JUMP_M = 0.2  # two messages further apart than this are logged as a jump (a reset of the frame?)


def yaw(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def wrap(a):
    return math.atan2(math.sin(a), math.cos(a))


def datagram(seq, stamp, x, y, z, heading, flags=0):
    return ODOM.pack(ODOM_MAGIC, 1, flags, 0, seq & 0xFFFFFFFF, stamp, x, y, z, heading)


def host_port(text):
    host, _, port = text.rpartition(":")
    return host, int(port)


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, file=sys.stderr, flush=True)


class Stop(Exception):
    """Time is up."""


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("--watchdog", required=True, metavar="HOST:PORT", help="the watchdog's --odom-link, on the inner network (port %d)" % WATCHDOG_PORT)
    a.add_argument("--rate", type=float, default=25.0, help="datagrams a second at most (default 25; 20-50)")
    a.add_argument("--yaw", choices=("odom", "imu"), default="odom", help="whose yaw goes out: /leg_odom2's (default) or /imu/data's in the odom frame")
    a.add_argument("--seconds", type=float, default=0.0, help="exit after this long; 0: run until stopped (default)")
    a.add_argument("--log-s", type=float, default=10.0, help="log counts this often")
    args = a.parse_args(argv)
    if not 1.0 <= args.rate <= 100.0:
        a.error("--rate must be 1 to 100")
    target = host_port(args.watchdog)

    import rclpy
    from nav_msgs.msg import Odometry
    from rclpy.node import Node
    from sensor_msgs.msg import Imu

    end = time.monotonic() + args.seconds if args.seconds > 0 else None
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    class Bridge(Node):
        def __init__(self):
            super().__init__("medbot_odom_bridge_readonly")
            self.o = None  # the newest /leg_odom2 message
            self.iyaw = None  # the newest /imu/data yaw
            self.offset = None  # --yaw imu: odom yaw minus imu yaw, at the first pair
            self.fresh = False  # a /leg_odom2 message came since the last datagram
            self.seq = 0
            self.n_odom = self.n_imu = self.sent = self.errors = self.jumps = 0
            self.last = None  # (x, y) of the last message, for the jump log
            self.logged = (time.monotonic(), 0, 0)
            self.create_subscription(Odometry, "/leg_odom2", self.on_odom, 50)
            self.create_subscription(Imu, "/imu/data", self.on_imu, 50)
            self.create_timer(1.0 / args.rate, self.tick)

        def on_odom(self, m):
            p = m.pose.pose.position
            if self.last is not None and math.hypot(p.x - self.last[0], p.y - self.last[1]) > JUMP_M:
                self.jumps += 1
                log("the odometry jumped from (%.2f, %.2f) to (%.2f, %.2f): a reset of the frame?" % (self.last[0], self.last[1], p.x, p.y))
            self.last = (p.x, p.y)
            self.o = m
            self.fresh = True
            self.n_odom += 1

        def on_imu(self, m):
            self.iyaw = yaw(m.orientation)
            self.n_imu += 1

        def tick(self):
            now = time.monotonic()
            if end is not None and now > end:
                raise Stop()
            if now - self.logged[0] >= args.log_s:
                self.report(now)
            if not self.fresh:
                return
            self.fresh = False
            m = self.o
            p, s = m.pose.pose, m.header.stamp
            heading, flags = yaw(p.orientation), 0
            if args.yaw == "imu":
                if self.iyaw is None:
                    return  # no IMU yet: nothing goes out, the watchdog hears silence
                if self.offset is None:
                    self.offset = wrap(heading - self.iyaw)
                    log("the IMU's yaw in the odom frame: odom yaw minus IMU yaw is %.1f deg" % math.degrees(self.offset))
                heading, flags = wrap(self.iyaw + self.offset), ODOM_YAW_IMU
            z = p.position.z if math.isfinite(p.position.z) else float("nan")
            self.seq += 1
            try:
                out.sendto(datagram(self.seq, s.sec + s.nanosec * 1e-9, p.position.x, p.position.y, z, heading, flags), target)
                self.sent += 1
            except OSError as e:
                self.errors += 1
                if self.errors in (1, 10, 100) or self.errors % 1000 == 0:
                    log("cannot reach the watchdog at %s:%d: %s (%d times)" % (target + (e, self.errors)))

        def report(self, now):
            t0, n0, s0 = self.logged
            span = max(now - t0, 1e-6)
            age = ""
            if self.o is not None:
                s = self.o.header.stamp
                age = ", the newest stamp %.0f ms old" % ((time.time() - (s.sec + s.nanosec * 1e-9)) * 1000)
            log("odometry %d (%.0f/s), imu %d, sent %d (%.0f/s), errors %d, jumps %d%s"
                % (self.n_odom, (self.n_odom - n0) / span, self.n_imu, self.sent, (self.sent - s0) / span, self.errors, self.jumps, age))
            self.logged = (now, self.n_odom, self.sent)

    rclpy.init()
    node = Bridge()
    log("odometry to %s:%d, %g a second at most, yaw from %s" % (target + (args.rate, args.yaw)))
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, Stop):
        pass
    finally:
        try:
            node.destroy_node()
            rclpy.shutdown()
        except Exception:
            pass
        out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
