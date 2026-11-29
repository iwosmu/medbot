"""Tags drawn from known poses, found again, and turned back into the robot's pose.

Every picture here is synthetic: drawn by medbot.localize.render with a known
camera (lens distortion included), not taken by the robot.
"""

import math
import shutil
import subprocess

import cv2
import numpy as np
import pytest

from medbot.localize.camera import Camera
from medbot.localize.detect import Detector, DetectorOptions
from medbot.localize.frames import Mount, T_map_robot, wrap
from medbot.localize.fusion import PoseFilter
from medbot.localize.localizer import Localizer
from medbot.localize.pose import fix_from_detection, fixes_from_frame, robot_on_map
from medbot.localize.render import render
from medbot.localize.stream import frames
from medbot.localize.tagmap import Tag, TagMap

CAM = Camera(1280, 720, 880.0, 882.0, 652.0, 349.0, (-0.30, 0.10, 0.0008, -0.0005, 0.0), focal_sigma=0.01, calibrated=True)
MOUNT = Mount(0.32, 0.01, 0.36, tilt=3.0, roll=0.5, pan=-0.6, measured=True)
TAG = Tag(7, 0.16, 2.0, 0.0, 0.35, 180.0)       # on the wall x = 2, looking back along -x
SIZES = {7: 0.16}


def picture(pose, tags=(TAG,), seed=0, mount=MOUNT, cam=CAM, roll=0.0, pitch=0.0, **kw):
    rng = np.random.default_rng(seed)
    kw.setdefault("noise", 2.0)
    kw.setdefault("blur_px", 0.6)
    return render(cam, T_map_robot(*pose, roll=roll, pitch=pitch) @ mount.T_robot_cam, list(tags), rng=rng, **kw)


def one(pose, **kw):
    dets = Detector(CAM).detect(picture(pose, **kw), SIZES)
    assert len(dets) == 1, f"expected one tag, found {len(dets)}"
    return dets[0]


@pytest.mark.parametrize("pose, pos_tol, yaw_tol_deg", [
    ((0.6, 0.5, -0.15), 0.02, 1.0),      # 1.5 m away, seen from the side
    ((0.3, -0.7, 0.35), 0.03, 1.0),
    ((-0.5, 0.9, -0.3), 0.05, 1.5),      # 2.7 m away
    ((-0.9, -1.1, 0.4), 0.06, 1.5),      # 3.1 m away
])
def test_robot_pose_from_one_tag(pose, pos_tol, yaw_tol_deg):
    d = one(pose)
    assert d.tag_id == 7 and d.rejected is None
    x, y, yaw = robot_on_map(d.T_cam_tag, TAG, MOUNT)
    assert math.hypot(x - pose[0], y - pose[1]) < pos_tol
    assert abs(wrap(yaw - pose[2])) < math.radians(yaw_tol_deg)
    assert d.reproj_px < 1.0 and d.ambiguity > 2.5 and 0 < d.quality <= 1


def test_corners_come_in_order_and_the_size_is_the_black_square():
    d = one((0.5, 0.0, 0.0))
    c = d.corners
    assert c[0, 0] < c[1, 0] and c[3, 0] < c[2, 0]      # top-left, top-right; bottom-left, bottom-right
    assert c[0, 1] < c[3, 1] and c[1, 1] < c[2, 1]
    # The lens is 2.0 - 0.5 - 0.32 = 1.18 m from the wall. A wrong idea of "size" (say, with the
    # white margin) would put the tag 25 % farther.
    assert d.range_m == pytest.approx(1.18, rel=0.015)


def test_a_leaning_body_does_not_spoil_the_pose():
    pose = (0.4, 0.5, -0.2)
    d = one(pose, roll=math.radians(3), pitch=math.radians(-3))
    x, y, yaw = robot_on_map(d.T_cam_tag, TAG, MOUNT)
    assert math.hypot(x - pose[0], y - pose[1]) < 0.03 and abs(wrap(yaw - pose[2])) < math.radians(1.5)


def test_seen_from_the_front_the_tag_turn_is_not_trusted_but_its_centre_is():
    """A square seen head-on from 3 m fits two poses. The fix then carries no turn."""
    det = Detector(CAM)
    turns_given, worst_centre, worst_given = 0, 0.0, 0.0
    for seed in range(20):
        pose = (-1.0, 0.05 * (seed % 5 - 2), 0.02 * (seed % 3 - 1))
        dets = det.detect(picture(pose, seed=seed, noise=3.0), SIZES)
        assert len(dets) == 1 and dets[0].rejected is None
        f = fix_from_detection(dets[0], TAG, MOUNT, CAM, 0.0)
        c, s = math.cos(pose[2]), math.sin(pose[2])
        dx, dy = TAG.x - pose[0], TAG.y - pose[1]
        worst_centre = max(worst_centre, math.hypot(f.ahead - (c * dx + s * dy), f.left - (-s * dx + c * dy)))
        if f.turn is not None:
            turns_given += 1
            worst_given = max(worst_given, abs(wrap(f.turn - (math.pi - pose[2]))))
    assert worst_centre < 0.06              # where the tag is: good in every picture
    assert turns_given < 20                 # how it is turned: not claimed every time
    assert worst_given < math.radians(6)    # and when it is claimed, it is right


def test_the_fix_says_how_unsure_it_is():
    near = fix_from_detection(one((0.6, 0.5, -0.15)), TAG, MOUNT, CAM, 0.0)
    far = fix_from_detection(one((-0.9, -1.1, 0.4)), TAG, MOUNT, CAM, 0.0)
    sd = lambda f: np.sqrt(np.diag(np.array(f.cov)))
    assert np.all(sd(far)[:2] >= sd(near)[:2]) and sd(near)[0] < 0.08 and sd(far)[0] < 0.25
    loose = Camera.guess()
    assert np.array(fix_from_detection(one((0.6, 0.5, -0.15)), TAG, MOUNT, loose, 0.0).cov)[0, 0] > np.array(near.cov)[0, 0] * 2


@pytest.mark.parametrize("kw, pose, why", [
    ({}, (-3.4, 0.0, 0.0), "small"),                                  # 5 m away: under the pixel limit
    ({"blur_px": 4.0}, (-0.6, 0.3, 0.0), "blurred"),
    ({}, (1.75, 1.05, -1.2), "oblique"),                              # looking along the wall
])
def test_poor_detections_are_rejected_with_a_reason(kw, pose, why):
    dets = Detector(CAM).detect(picture(pose, **kw), SIZES)
    assert dets, "the tag was not found at all, so nothing was rejected"
    assert dets[0].rejected is not None and dets[0].rejected.startswith(why), dets[0].rejected
    assert dets[0].quality == 0.0
    assert fixes_from_frame(dets, TagMap({7: TAG}), MOUNT, CAM, 0.0) == []


def test_limits_are_options():
    img = picture((-1.0, 0.3, 0.0))
    assert Detector(CAM).detect(img, SIZES)[0].rejected is None
    strict = Detector(CAM, DetectorOptions(max_range_m=2.0, min_side_px=10))
    assert strict.detect(img, SIZES)[0].rejected.startswith("far")


def test_a_tag_that_is_not_in_the_map_or_is_cut_by_the_edge_is_not_used():
    d = Detector(CAM).detect(picture((0.6, 0.5, -0.15)), {})[0]
    assert d.rejected == "not in the tag map" and d.T_cam_tag is None
    cut = Detector(CAM, DetectorOptions(border_px=600)).detect(picture((0.6, 0.5, -0.15)), SIZES)[0]
    assert cut.rejected.startswith("cut")
    with pytest.raises(ValueError, match="1280x720"):
        Detector(CAM).detect(np.zeros((480, 640), np.uint8), SIZES)


def test_two_tags_in_one_picture_settle_the_turn_of_both():
    left = Tag(3, 0.16, 2.0, 0.45, 0.35, 180.0)
    right = Tag(4, 0.16, 2.0, -0.45, 0.55, 180.0)
    tm = TagMap({3: left, 4: right})
    pose = (-1.0, 0.0, 0.0)   # head-on from 3 m: each tag alone is ambiguous
    for seed in range(6):
        dets = Detector(CAM).detect(picture(pose, tags=(left, right), seed=seed, noise=3.0), {3: 0.16, 4: 0.16})
        fixes = fixes_from_frame(dets, tm, MOUNT, CAM, 1.0)
        assert len(fixes) == 2
        for f in fixes:
            assert f.turn is not None
            x, y, yaw = f.pose_on_map
            assert math.hypot(x - pose[0], y - pose[1]) < 0.08 and abs(wrap(yaw - pose[2])) < math.radians(2.5)


def test_localizer_end_to_end_with_a_wrong_start_pose():
    tm = TagMap({7: TAG})
    loc = Localizer(tm, CAM, MOUNT)
    true = (0.5, 0.4, -0.1)
    loc.set_pose(0.75, 0.2, 0.0, sigma_xy=0.3, sigma_yaw=math.radians(10), stamp=0.0)
    rep = loc.frame(picture(true), 0.0)
    assert [r.accepted for r in rep.results] == [True]
    assert abs(rep.height_errors[7]) < 0.02          # the tag is seen at the height the map gives it
    e = loc.estimate()
    assert math.hypot(e.x - true[0], e.y - true[1]) < 0.05 and abs(wrap(e.yaw - true[2])) < math.radians(2)
    assert e.sources == ("tags",) and e.sigma_xy < 0.1
    d = rep.as_dict()
    assert d["fixes"][0]["accepted"] and d["detections"][0]["id"] == 7
    # The same tag, but the map has it 1.5 m from where it hangs: rejected, and said so.
    wrong = Localizer(TagMap({7: Tag(7, 0.16, 2.0, 1.5, 0.35, 180.0)}), CAM, MOUNT)
    wrong.set_pose(*true, sigma_xy=0.1, sigma_yaw=math.radians(3), stamp=0.0)
    res = wrong.frame(picture(true), 0.0).results[0]
    assert not res.accepted and "disagrees" in res.reason
    assert wrong.estimate().fixes_rejected == 1


def test_a_wrong_mount_height_shows_up_as_a_height_error():
    loc = Localizer(TagMap({7: TAG}), CAM, Mount(0.32, 0.01, 0.46, tilt=3.0, roll=0.5, pan=-0.6))
    rep = loc.look(picture((0.5, 0.4, -0.1)), 0.0)
    assert rep.height_errors[7] == pytest.approx(0.10, abs=0.02)
    fix = rep.as_dict()["fixes"][0]          # looked at, not used: the fix is listed, with no verdict
    assert fix["tag"] == 7 and "accepted" not in fix


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_tags_survive_h264_and_the_video_file_reader(tmp_path):
    poses = [(0.6 - 0.05 * i, 0.5, -0.15) for i in range(12)]
    video = tmp_path / "walk.mp4"
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "1280x720", "-r", "10", "-i", "-",
                          "-c:v", "libx264", "-b:v", "2M", "-bf", "0", "-pix_fmt", "yuv420p", str(video)], stdin=subprocess.PIPE)
    for i, pose in enumerate(poses):
        p.stdin.write(picture(pose, seed=i).tobytes())
    p.stdin.close()
    assert p.wait() == 0
    det, got = Detector(CAM), []
    for stamp, img in frames(str(video)):
        assert img.shape == (720, 1280, 3)
        d = [x for x in det.detect(img, SIZES) if x.rejected is None]
        assert len(d) == 1
        got.append((stamp, robot_on_map(d[0].T_cam_tag, TAG, MOUNT)))
    assert len(got) == 12 and got[3][0] == pytest.approx(0.3)
    for (stamp, (x, y, yaw)), pose in zip(got, poses):
        assert math.hypot(x - pose[0], y - pose[1]) < 0.04 and abs(wrap(yaw - pose[2])) < math.radians(1.5)


def test_a_stream_error_does_not_carry_the_password():
    """Review of PR #101: the camera URL's user name and password stay out of error messages."""
    with pytest.raises(OSError) as live:
        next(frames("rtsp://cerber:s3cret@127.0.0.1:1/cam?token=t0k", open_timeout=0.5, reconnect=False))
    assert "127.0.0.1:1/cam" in str(live.value) and "s3cret" not in str(live.value) and "t0k" not in str(live.value)
    with pytest.raises(OSError) as video:
        next(frames("file://cerber:s3cret@nowhere/missing.mp4"))
    assert "s3cret" not in str(video.value)
