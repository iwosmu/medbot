"""The command link to Cerber, a DeepRobotics Lite3.

The Lite3's motion controller takes UDP datagrams on port 43893. The format
comes from the vendor's ROS package (DeepRoboticsLab/Lite3_ROS,
Jetson2Motion.cpp) and the community SDK (infodriver/lite3-sdk). It was
first tried on our robot in the robot-bridge repository, 2026-11-26.

* A velocity is three datagrams, one per axis: a 12-byte header
  (code, size 8, type 1, all int32) and one float64.
    320  forward, m/s
    325  left, m/s
    321  turn, rad/s, sign flipped (the vendor sends -angular.z)
* A "simple" command is the header alone: code, value, type 0.
* The robot obeys velocities only in auto mode. With `auto_mode` on, every
  velocity goes out with a heartbeat and the auto-mode frame, and every stop
  ends with the manual-mode frame. So the robot is in auto mode only while
  we drive, and its own pad has it back as soon as we stop.
* Stand/sit is one toggle frame. It stands a lying robot up and sits a
  standing one down. Send it once: a second one undoes the first.
"""

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass

VX, VY, YAW = 320, 325, 321
VELOCITY = struct.Struct("<iiid")
STAND_SIT = 0x21010202
AUTO_MODE = 0x21010C03
MANUAL_MODE = 0x21010C02
HEARTBEAT = 0x21040001

# A datagram can be lost. A stop must not be.
ZERO_REPEATS = 3


def velocity(code: int, value: float) -> bytes:
    return VELOCITY.pack(code, 8, 1, float(value))


def simple(code: int, value: int = 0) -> bytes:
    return struct.pack("<III", code, value & 0xFFFFFFFF, 0)


def command(vx: float, vy: float, yaw: float) -> list[bytes]:
    """The three datagrams for one body velocity. m/s and rad/s, yaw positive to the left."""
    return [velocity(VX, vx), velocity(VY, vy), velocity(YAW, -yaw)]


@dataclass(frozen=True)
class FullStick:
    """The speed a full stick (1.0) asks for. Slow on purpose."""

    vx: float = 0.3
    vy: float = 0.15
    yaw: float = 0.5


class Lite3Link:
    """Sends commands to the robot. Every method returns True when the datagrams left this host."""

    def __init__(self, host: str, port: int = 43893, full_stick: FullStick = FullStick(), auto_mode: bool = True):
        self.address = (host, port)
        self.full_stick = full_stick
        self.auto_mode = auto_mode
        self._beats = 0
        self._sock: socket.socket | None = None
        self.last_error: str | None = None

    def send(self, vx: float, vy: float, yaw: float) -> bool:
        """Sticks from -1 to 1, turned into speeds."""
        s = self.full_stick
        frames = command(vx * s.vx, vy * s.vy, yaw * s.yaw)
        if self.auto_mode:
            self._beats += 1  # the controller skips a zero heartbeat
            frames = [simple(HEARTBEAT, self._beats), simple(AUTO_MODE), *frames]
        return self._write(frames)

    def stop(self) -> bool:
        frames = command(0.0, 0.0, 0.0) * ZERO_REPEATS
        if self.auto_mode:
            frames.append(simple(MANUAL_MODE))  # hand the robot back to its pad
        return self._write(frames)

    def stand_sit(self) -> bool:
        return self._write([simple(STAND_SIT)])

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def _write(self, datagrams: list[bytes]) -> bool:
        try:
            if self._sock is None:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            for d in datagrams:
                self._sock.sendto(d, self.address)
        except OSError as e:
            # No route yet: the laptop is not on the robot's wifi.
            self.last_error = str(e)
            self.close()
            return False
        self.last_error = None
        return True
