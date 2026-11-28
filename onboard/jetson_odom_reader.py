"""Read the robot's odometry on its Jetson and print it as JSON lines, for medbot --robot-odom.

It only subscribes: /leg_odom2 (nav_msgs/Odometry), /imu/data (sensor_msgs/Imu) and
/us_publisher/ultrasound_distance (std_msgs/Float64). It publishes nothing, calls no
service, writes no file and installs nothing. It prints one line 10 times a second:

    {"n": odometry messages so far, "st": the odometry's stamp in s, "x", "y", "z", "yaw",
     "vx", "vy", "wz", "iyaw", "ax", "az", "gz", "us"}

Keys of a topic that has sent nothing yet are left out. It exits by itself after
--seconds (default 1200), and at once when the reader of its output goes away (a closed
SSH pipe). Run it with the robot's ROS 2 environment sourced, from stdin, as in
onboard/README.md:

    python3 -u - --seconds 1200 < jetson_odom_reader.py

This is the script that was run on 2026-11-28 (issue #10), with the time limit moved
inside it and the exit on a closed pipe made explicit. This file as it is has not run
on the robot yet.
"""

import argparse
import json
import math
import sys
import time


def yaw(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def line(n, o, i, u):
    """The JSON line for the newest messages (each may be None)."""
    d = {"n": n}
    if o is not None:
        p, t, s = o.pose.pose, o.twist.twist, o.header.stamp
        d.update(st=round(s.sec + s.nanosec * 1e-9, 3), x=round(p.position.x, 4), y=round(p.position.y, 4), z=round(p.position.z, 4),
                 yaw=round(yaw(p.orientation), 4), vx=round(t.linear.x, 3), vy=round(t.linear.y, 3), wz=round(t.angular.z, 3))  # fmt: skip
    if i is not None:
        d.update(iyaw=round(yaw(i.orientation), 4), ax=round(i.linear_acceleration.x, 2), az=round(i.linear_acceleration.z, 2), gz=round(i.angular_velocity.z, 3))
    if u is not None:
        d["us"] = round(u, 3)
    return json.dumps(d)


class Stop(Exception):
    """Time is up, or nobody reads the output any more."""


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("--seconds", type=float, default=1200.0, help="exit after this long (default 1200)")
    a.add_argument("--rate", type=float, default=10.0, help="lines a second (default 10)")
    args = a.parse_args(argv)

    import rclpy
    from nav_msgs.msg import Odometry
    from rclpy.node import Node
    from sensor_msgs.msg import Imu
    from std_msgs.msg import Float64

    end = time.monotonic() + args.seconds

    class Reader(Node):
        def __init__(self):
            super().__init__("medbot_reader_readonly")
            self.o = self.i = self.u = None
            self.n = 0
            self.create_subscription(Odometry, "/leg_odom2", self.on_o, 10)
            self.create_subscription(Imu, "/imu/data", self.on_i, 10)
            self.create_subscription(Float64, "/us_publisher/ultrasound_distance", self.on_u, 10)
            self.create_timer(1.0 / args.rate, self.tick)

        def on_o(self, m):
            self.o = m
            self.n += 1

        def on_i(self, m):
            self.i = m

        def on_u(self, m):
            self.u = m.data

        def tick(self):
            if time.monotonic() > end:
                raise Stop("time is up")
            try:
                print(line(self.n, self.o, self.i, self.u), flush=True)
            except (BrokenPipeError, OSError, ValueError):
                raise Stop("nobody reads the output") from None

    rclpy.init()
    node = Reader()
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
        try:
            sys.stdout.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
