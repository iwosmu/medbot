"""Frames and conventions, checked with numbers worked out by hand.

These do not use the renderer: a renderer and a solver that share one wrong
convention would agree with each other and both be wrong.
"""

import math
import subprocess
import sys

import numpy as np
import pytest

from medbot.localize.frames import Mount, T_map_robot, T_map_tag, inv_T, pose2d

F, CX, CY = 900.0, 640.0, 360.0


def pixel(T_map_cam, point):
    """A map point in the picture of a plain pinhole (f 900, centre 640, 360)."""
    x, y, z = (inv_T(T_map_cam) @ np.r_[point, 1.0])[:3]
    assert z > 0, "the point is behind the camera"
    return CX + F * x / z, CY + F * y / z


def test_tag_straight_ahead_is_in_the_middle_of_the_picture():
    # Robot at the map's origin looking along +x. Camera 0.3 m ahead of the body centre, 0.35 m up, level.
    mount = Mount(forward=0.3, left=0.0, height=0.35)
    u, v = pixel(T_map_robot(0, 0, 0) @ mount.T_robot_cam, [2.0, 0.0, 0.35])
    assert (u, v) == pytest.approx((640.0, 360.0))


def test_robot_steps_left_and_the_tag_moves_right_in_the_picture():
    mount = Mount(forward=0.3, left=0.0, height=0.35)
    u, v = pixel(T_map_robot(0, 0.5, 0) @ mount.T_robot_cam, [2.0, 0.0, 0.35])
    # The tag is now 0.5 m to the robot's right and 1.7 m ahead of the lens: 900 * 0.5 / 1.7 px right.
    assert u == pytest.approx(640 + 900 * 0.5 / 1.7)
    assert v == pytest.approx(360.0)


def test_higher_things_are_higher_in_the_picture_and_tilt_up_moves_them_down():
    level = Mount(forward=0.0, height=0.35)
    _, v = pixel(T_map_robot(0, 0, 0) @ level.T_robot_cam, [2.0, 0.0, 0.85])
    assert v == pytest.approx(360 - 900 * 0.5 / 2.0)  # 0.5 m above the lens: up is a smaller row
    up = Mount(forward=0.0, height=0.35, tilt=10.0)
    _, v2 = pixel(T_map_robot(0, 0, 0) @ up.T_robot_cam, [2.0, 0.0, 0.35])
    assert v2 == pytest.approx(360 + 900 * math.tan(math.radians(10)))


def test_robot_turns_left_and_things_move_right():
    mount = Mount(forward=0.0, height=0.35)
    u, _ = pixel(T_map_robot(0, 0, math.radians(10)) @ mount.T_robot_cam, [2.0, 0.0, 0.35])
    assert u == pytest.approx(640 + 900 * math.tan(math.radians(10)))


def test_pan_left_looks_left():
    mount = Mount(forward=0.0, height=0.35, pan=90.0)
    u, v = pixel(T_map_robot(0, 0, 0) @ mount.T_robot_cam, [0.0, 3.0, 0.35])  # a point to the robot's left
    assert (u, v) == pytest.approx((640.0, 360.0))


def test_tag_axes_on_the_map():
    # A tag on the wall x = 2 that looks back along -x. Seen from the origin, its right is the map's -y.
    T = T_map_tag(2.0, 0.0, 0.35, math.radians(180))
    assert T[:3, 0] == pytest.approx([0, -1, 0], abs=1e-12)   # tag x: to the viewer's right
    assert T[:3, 1] == pytest.approx([0, 0, 1], abs=1e-12)    # tag y: up
    assert T[:3, 2] == pytest.approx([-1, 0, 0], abs=1e-12)   # tag z: out of the wall, at the viewer
    assert T[:3, 3] == pytest.approx([2.0, 0.0, 0.35])
    # It is a proper rotation for any facing.
    R = T_map_tag(0, 0, 0, 0.7)[:3, :3]
    assert R @ R.T == pytest.approx(np.eye(3), abs=1e-12) and np.linalg.det(R) == pytest.approx(1.0)


def test_pose2d_reads_back_the_robot_pose_from_a_leaning_body():
    x, y, yaw = pose2d(T_map_robot(1.0, -2.0, 0.8, roll=0.03, pitch=-0.05))
    assert (x, y) == pytest.approx((1.0, -2.0))
    assert yaw == pytest.approx(0.8, abs=1e-3)


def test_mount_round_trip(tmp_path):
    m = Mount(0.31, -0.02, 0.36, tilt=4.0, roll=-1.5, pan=2.0, measured=True)
    back = Mount.from_T(m.T_robot_cam)
    for k in ("forward", "left", "height", "tilt", "roll", "pan"):
        assert getattr(back, k) == pytest.approx(getattr(m, k), abs=1e-9)
    m.save(tmp_path / "mount.yaml")
    assert Mount.load(tmp_path / "mount.yaml") == m


def test_the_plain_data_modules_do_not_load_opencv():
    code = ("import sys; import medbot.localize, medbot.localize.fusion, medbot.localize.frames, "
            "medbot.localize.localizer, medbot.localize.tagmap, medbot.localize.camera; "
            "assert 'cv2' not in sys.modules, 'cv2 was imported'")
    subprocess.run([sys.executable, "-c", code], check=True)
