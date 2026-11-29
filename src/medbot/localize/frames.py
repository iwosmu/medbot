"""Frames and the camera's place on the robot. numpy only.

Map:    x to the right of the map picture, y up the picture, z up from the floor. Metres.
        Yaw is counter-clockwise from +x, in radians.
Robot:  x forward, y left, z up. Its origin is on the floor, under the middle of the body.
Camera: OpenCV's: x right, y down, z out of the lens.
Tag:    x to the right and y up as you look at the tag, z out of the tag towards you.

T_a_b is a 4x4 matrix that takes a point given in frame b to frame a.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

# The camera's axes written in the robot's frame, for a camera that looks straight ahead.
R_ROBOT_CAM_LEVEL = np.array([[0.0, 0.0, 1.0], [-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]])


def wrap(a: float) -> float:
    """An angle in (-pi, pi]."""
    return math.atan2(math.sin(a), math.cos(a))


def rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0, 0], [0, c, -s], [0, s, c]])


def rot_y(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1.0, 0], [-s, 0, c]])


def rot_z(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])


def make_T(R: np.ndarray, t) -> np.ndarray:
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = np.asarray(t, dtype=float).reshape(3)
    return T


def inv_T(T: np.ndarray) -> np.ndarray:
    R, t = T[:3, :3], T[:3, 3]
    return make_T(R.T, -R.T @ t)


def T_map_robot(x: float, y: float, yaw: float, *, z: float = 0.0, roll: float = 0.0, pitch: float = 0.0) -> np.ndarray:
    """The robot on the map. pitch is nose up, roll is right side down; both 0 for a level body."""
    return make_T(rot_z(yaw) @ rot_y(-pitch) @ rot_x(roll), [x, y, z])


def pose2d(T: np.ndarray) -> tuple[float, float, float]:
    """(x, y, yaw) of a frame whose x axis points forward: where its x axis points on the floor."""
    return float(T[0, 3]), float(T[1, 3]), math.atan2(T[1, 0], T[0, 0])


def T_map_tag(x: float, y: float, z: float, facing: float) -> np.ndarray:
    """A tag flat on a wall. (x, y, z) is its centre; facing is the yaw its printed side looks along."""
    c, s = math.cos(facing), math.sin(facing)
    R = np.array([[-s, 0.0, c], [c, 0.0, s], [0.0, 1.0, 0.0]])  # columns: the tag's x, y, z
    return make_T(R, [x, y, z])


@dataclass(frozen=True)
class Mount:
    """Where the camera sits on the robot. Lengths in metres, angles in degrees.

    forward, left, height: the lens in the robot's frame (height is above the floor
    while the robot stands). tilt: up is positive. roll: clockwise as the camera
    sees it is positive. pan: to the left is positive.
    """

    forward: float = 0.30
    left: float = 0.0
    height: float = 0.35
    tilt: float = 0.0
    roll: float = 0.0
    pan: float = 0.0
    measured: bool = False  # False: these are guesses, not Cerber's numbers

    @property
    def T_robot_cam(self) -> np.ndarray:
        R = rot_z(math.radians(self.pan)) @ rot_y(-math.radians(self.tilt)) @ rot_x(math.radians(self.roll))
        return make_T(R @ R_ROBOT_CAM_LEVEL, [self.forward, self.left, self.height])

    @classmethod
    def from_T(cls, T_robot_cam: np.ndarray, measured: bool = True) -> "Mount":
        R = T_robot_cam[:3, :3] @ R_ROBOT_CAM_LEVEL.T
        pan = math.atan2(R[1, 0], R[0, 0])
        tilt = math.asin(max(-1.0, min(1.0, R[2, 0])))
        roll = math.atan2(R[2, 1], R[2, 2])
        t = T_robot_cam[:3, 3]
        return cls(float(t[0]), float(t[1]), float(t[2]), math.degrees(tilt), math.degrees(roll), math.degrees(pan), measured)

    def save(self, path: str | Path) -> None:
        import yaml

        from ..files import out_path

        head = "# The camera's place on the robot (medbot.localize). Metres and degrees.\n"
        out_path(path, (".yaml", ".yml")).write_text(head + yaml.safe_dump({k: (round(v, 4) if isinstance(v, float) else v) for k, v in asdict(self).items()}, sort_keys=False))

    @classmethod
    def load(cls, path: str | Path) -> "Mount":
        import yaml

        from ..files import MB, read_text

        d = yaml.safe_load(read_text(path, (".yaml", ".yml"), MB)) or {}
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})
