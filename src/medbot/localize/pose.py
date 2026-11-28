"""From a tag seen by the camera to the robot's place on the map.

    robot on map = tag on map  x  (tag in camera)^-1  x  (camera on robot)^-1

The filter does not take that pose directly. It takes what was measured: where
the tag is in the robot's frame (2 numbers, safe), and how the tag is turned
(1 number, used only when the square's two possible poses are told apart).
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from .camera import Camera
from .detect import Detection, square_points, to_T
from .frames import Mount, inv_T, pose2d, wrap
from .fusion import TagFix
from .tagmap import Tag, TagMap

# The second pose must fit this many times worse before the tag's turn is believed.
AMBIGUITY_RATIO = 2.5
# ... and the tag must be at least this large in the picture. Below it, noise alone
# makes the wrong pose fit better now and then (seen in the synthetic tests at 4.5 m).
TURN_MIN_SIDE_PX = 45.0
# What the fix cannot know better than: how well a person placed the tag and measured the mount.
TAG_PLACE_SIGMA_M = 0.04
TAG_FACING_SIGMA_DEG = 3.0


def robot_on_map(T_cam_tag: np.ndarray, tag: Tag, mount: Mount) -> tuple[float, float, float]:
    """(x, y, yaw) of the robot on the map from one tag."""
    return pose2d(tag.T_map_tag @ inv_T(T_cam_tag) @ inv_T(mount.T_robot_cam))


def tag_in_robot(T_cam_tag: np.ndarray, tag: Tag, mount: Mount) -> tuple[float, float, float]:
    """Where the tag is for the robot: (ahead, to the left, the tag's facing as a yaw), on the floor plane.

    The body may lean; the tag hangs upright, and that gives the floor plane.
    """
    x, y, yaw = robot_on_map(T_cam_tag, tag, mount)
    dx, dy = tag.x - x, tag.y - y
    c, s = math.cos(yaw), math.sin(yaw)
    return c * dx + s * dy, -s * dx + c * dy, wrap(math.radians(tag.facing) - yaw)


def fix_from_detection(det: Detection, tag: Tag, mount: Mount, camera: Camera, stamp: float, *, turn_known: bool | None = None) -> TagFix:
    """One detection as a measurement for the filter, with its uncertainty."""
    z = np.array(tag_in_robot(det.T_cam_tag, tag, mount))
    # The corner noise, pushed through the chain by small steps in the 6 pose numbers.
    p0 = np.concatenate([det.rvec, det.tvec])
    J = np.zeros((3, 6))
    for i in range(6):
        e = np.zeros(6)
        e[i] = 1e-5
        zp = np.array(tag_in_robot(to_T(p0[:3] + e[:3], p0[3:] + e[3:]), tag, mount))
        zm = np.array(tag_in_robot(to_T(p0[:3] - e[:3], p0[3:] - e[3:]), tag, mount))
        d = zp - zm
        d[2] = wrap(d[2])
        J[:, i] = d / 2e-5
    cov = J @ det.pose_cov @ J.T
    # A wrong focal length puts the tag nearer or farther. A lens that was never
    # calibrated also bends the picture, which moves the tag sideways and turns it;
    # focal_sigma stands for all of that.
    r = math.hypot(z[0], z[1])
    cov += np.diag([(camera.focal_sigma * r) ** 2, (camera.focal_sigma * r) ** 2, camera.focal_sigma ** 2])
    cov += np.diag([TAG_PLACE_SIGMA_M ** 2, TAG_PLACE_SIGMA_M ** 2, math.radians(TAG_FACING_SIGMA_DEG) ** 2])
    if turn_known is None:
        turn_known = det.T_cam_tag_alt is None or (det.ambiguity >= AMBIGUITY_RATIO and det.side_px >= TURN_MIN_SIDE_PX)
    x, y, yaw = robot_on_map(det.T_cam_tag, tag, mount)
    return TagFix(stamp=stamp, tag_id=tag.id, tag_x=tag.x, tag_y=tag.y, tag_facing=math.radians(tag.facing),
                  ahead=float(z[0]), left=float(z[1]), turn=float(z[2]) if turn_known else None,
                  cov=tuple(map(tuple, cov.tolist())), pose_on_map=(x, y, yaw), quality=det.quality)


def joint_camera_pose(dets: list[Detection], tags: TagMap, camera: Camera) -> np.ndarray | None:
    """T_map_cam from all corners of two or more tags at once. One pose, no flip."""
    obj, img = [], []
    for d in dets:
        t = tags.tags[d.tag_id]
        obj.append((t.T_map_tag @ np.c_[square_points(t.size), np.ones(4)].T).T[:, :3])
        img.append(d.corners)
    obj, img = np.concatenate(obj), np.concatenate(img)
    best = None
    lead = max(dets, key=lambda d: d.side_px)
    for T_cam_tag in (lead.T_cam_tag, lead.T_cam_tag_alt):
        if T_cam_tag is None:
            continue
        T0 = T_cam_tag @ inv_T(tags.tags[lead.tag_id].T_map_tag)  # T_cam_map to start from
        rvec0, tvec0 = cv2.Rodrigues(T0[:3, :3])[0], T0[:3, 3].reshape(3, 1).copy()
        ok, rvec, tvec = cv2.solvePnP(obj, img, camera.K, camera.D, rvec0, tvec0, useExtrinsicGuess=True, flags=cv2.SOLVEPNP_ITERATIVE)
        if not ok:
            continue
        proj, _ = cv2.projectPoints(obj, rvec, tvec, camera.K, camera.D)
        err = float(np.sqrt(np.mean(np.sum((proj.reshape(-1, 2) - img) ** 2, axis=1))))
        if best is None or err < best[0]:
            best = (err, to_T(rvec.ravel(), tvec.ravel()))
    if best is None or best[0] > 3.0:
        return None
    return inv_T(best[1])


def fixes_from_frame(dets: list[Detection], tags: TagMap, mount: Mount, camera: Camera, stamp: float) -> list[TagFix]:
    """All usable detections of one picture as fixes. With two or more tags in the
    picture, one joint solve tells every tag's two poses apart."""
    good = [d for d in dets if d.rejected is None and d.tag_id in tags.tags]
    T_map_cam = joint_camera_pose(good, tags, camera) if len(good) >= 2 else None
    out = []
    for d in good:
        tag, known = tags.tags[d.tag_id], None
        if T_map_cam is not None:
            want = inv_T(T_map_cam) @ tag.T_map_tag
            angle = lambda T: math.acos(max(-1.0, min(1.0, (np.trace(T[:3, :3].T @ want[:3, :3]) - 1) / 2)))
            if d.T_cam_tag_alt is not None and angle(d.T_cam_tag_alt) < angle(d.T_cam_tag):
                d.T_cam_tag, d.T_cam_tag_alt = d.T_cam_tag_alt, d.T_cam_tag
                d.rvec, d.tvec = cv2.Rodrigues(d.T_cam_tag[:3, :3])[0].ravel(), d.T_cam_tag[:3, 3].copy()
            known = True
        out.append(fix_from_detection(d, tag, mount, camera, stamp, turn_known=known))
    return out
