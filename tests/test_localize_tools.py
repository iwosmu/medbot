"""The tag map file, the printed sheets, the camera calibration, the mount check and the bench run.

The calibration and mount pictures are synthetic: the board drawn through a
known lens. No video from the robot's camera has been used.
"""

import json
import math
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest

from medbot.localize import __main__ as cli
from medbot.localize.bench import Grid, Sim, place_tags, route, run
from medbot.localize.calibrate import calibrate, coverage, mount_from_board, pick_views, verdict
from medbot.localize.camera import Camera
from medbot.localize.detect import Detector, cells
from medbot.localize.frames import Mount, inv_T, make_T, rot_x, rot_y, rot_z
from medbot.localize.render import render_board
from medbot.localize.sheet import board_page, charuco_board, save_pages, tag_page
from medbot.localize.tagmap import TagMap

LENS = Camera(1280, 720, 880.0, 882.0, 652.0, 349.0, (-0.30, 0.10, 0.0008, -0.0005, 0.0), calibrated=True)


# -- tag map ---------------------------------------------------------------------

def test_the_example_tag_map_loads():
    tm = TagMap.load(cli.EXAMPLE_TAGS)
    assert tm.family == "tag36h11" and sorted(tm.tags) == [0, 1, 2]
    t = tm.tags[0]
    assert (t.size, t.x, t.y, t.z, t.facing) == (0.16, 2.0, 0.0, 0.35, 180.0)
    assert (tm.tags[2].size, tm.tags[2].z) == (0.12, 0.40)       # its own size and height
    assert t.T_map_tag[:3, 2] == pytest.approx([-1, 0, 0], abs=1e-12)


def test_tag_map_round_trip_and_errors(tmp_path):
    tm = TagMap.load(cli.EXAMPLE_TAGS)
    tm.save(tmp_path / "t.yaml")
    assert TagMap.load(tmp_path / "t.yaml").tags == tm.tags
    (tmp_path / "twice.yaml").write_text("size: 0.1\nheight: 0.3\ntags:\n - {id: 1, x: 0, y: 0, facing: 0}\n - {id: 1, x: 1, y: 0, facing: 0}\n")
    with pytest.raises(ValueError, match="twice"):
        TagMap.load(tmp_path / "twice.yaml")
    (tmp_path / "nosize.yaml").write_text("tags:\n - {id: 1, x: 0, y: 0, facing: 0}\n")
    with pytest.raises(ValueError, match="no size"):
        TagMap.load(tmp_path / "nosize.yaml")
    (tmp_path / "fam.yaml").write_text("family: qr\ntags: []\n")
    with pytest.raises(ValueError, match="family"):
        TagMap.load(tmp_path / "fam.yaml")


# -- printed sheets ----------------------------------------------------------------

def test_tag_page_is_true_size_and_reads_back(tmp_path):
    dpi = 300
    page = tag_page("tag36h11", 23, 0.16, "a4", dpi)
    assert page.shape == (round(297 / 25.4 * dpi), round(210 / 25.4 * dpi))
    small = cv2.resize(page, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    corners, ids, _ = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)).detectMarkers(small)
    assert ids.ravel().tolist() == [23]
    c = corners[0].reshape(4, 2) * 4
    side_mm = np.linalg.norm(c[0] - c[1]) / dpi * 25.4
    assert side_mm == pytest.approx(160.0, abs=1.0)             # the black square, edge to edge
    # White all round it, one cell wide at least.
    cell = 160.0 / cells("tag36h11") / 25.4 * dpi
    x0, y0, x1, y1 = c[:, 0].min(), c[:, 1].min(), c[:, 0].max(), c[:, 1].max()
    ring = page[int(y0 - cell * 0.9):int(y1 + cell * 0.9), int(x0 - cell * 0.9):int(x1 + cell * 0.9)].copy()
    ring[int(cell * 0.9) - 3:-int(cell * 0.9) + 3, int(cell * 0.9) - 3:-int(cell * 0.9) + 3] = 255
    assert ring.min() > 100 or (ring < 100).mean() < 0.01       # only the thin centre marks
    out = save_pages([page, page], tmp_path / "tags.pdf", dpi)
    assert out[0].read_bytes()[:5] == b"%PDF-"
    from PIL import Image
    png = save_pages([page], tmp_path / "tag.png", dpi)[0]
    assert Image.open(png).info["dpi"] == pytest.approx((300, 300), abs=0.1)


def test_a_tag_too_large_for_the_paper_is_refused():
    with pytest.raises(ValueError, match="does not fit"):
        tag_page("tag36h11", 1, 0.25, "a4")
    assert tag_page("tag36h11", 1, 0.22, "a3").shape[0] > 4000


def test_sheet_and_board_commands_write_files(tmp_path, capsys):
    assert cli.main(["sheet", "--tags", str(cli.EXAMPLE_TAGS), "--out", str(tmp_path / "t.pdf"), "--dpi", "100"]) == 0
    assert cli.main(["board", "--out", str(tmp_path / "b.png"), "--dpi", "100"]) == 0
    assert (tmp_path / "t.pdf").stat().st_size > 1000 and (tmp_path / "b.png").exists()
    assert "100 %" in capsys.readouterr().out
    assert cli.main(["sheet", "--out", str(tmp_path / "x.pdf")]) == 2
    assert cli.main(["example"]) == 0 and "facing" in capsys.readouterr().out


# -- calibration ---------------------------------------------------------------------

def board_views(n, seed=1, cam=LENS):
    """The board held in front of the lens n times: near, far, tilted, in every part of the picture."""
    rng = np.random.default_rng(seed)
    board = charuco_board()
    cols, rows = board.getChessboardSize()
    half = np.array([cols, rows, 0]) * board.getSquareLength() / 2
    for i in range(n):
        z = rng.uniform(0.35, 0.8)
        centre = np.array([rng.uniform(-0.45, 0.45) * z, rng.uniform(-0.25, 0.25) * z, z])
        R = rot_z(rng.uniform(-0.2, 0.2)) @ rot_y(rng.uniform(-0.6, 0.6)) @ rot_x(rng.uniform(-0.6, 0.6))
        yield render_board(cam, make_T(R, centre - R @ half), board, noise=2.0, blur_px=0.6, rng=rng)


def test_calibration_recovers_a_known_lens():
    views, size, seen = pick_views(board_views(40))
    assert size == (1280, 720) and seen >= 30 and len(views) >= 25
    cam = calibrate(views, size)
    assert cam.calibrated and cam.extra["rms_px"] < 0.6
    assert cam.fx == pytest.approx(880.0, rel=0.01) and cam.fy == pytest.approx(882.0, rel=0.01)
    assert cam.cx == pytest.approx(652.0, abs=6) and cam.cy == pytest.approx(349.0, abs=6)
    assert cam.dist[0] == pytest.approx(-0.30, abs=0.03)
    assert cam.focal_sigma <= 0.03 and coverage(views, size) >= 0.75
    assert verdict(cam)[0].startswith("Good")


def test_calibration_refuses_too_few_views_and_warns_about_poor_cover():
    views, size, _ = pick_views(board_views(5))
    with pytest.raises(ValueError, match="8 is the least"):
        calibrate(views, size)
    # The board held still in the middle: many pictures, one view.
    still = [next(board_views(1))] * 12
    kept, size, seen = pick_views(still)
    assert seen == 12 and len(kept) == 1


def test_camera_file_round_trip(tmp_path):
    views, size, _ = pick_views(board_views(14))
    cam = calibrate(views, size)
    cam.save(tmp_path / "camera.yaml")
    back = Camera.load(tmp_path / "camera.yaml")
    assert back.fx == pytest.approx(cam.fx, abs=1e-3) and back.dist == pytest.approx(cam.dist, abs=1e-6) and back.calibrated
    half = back.scaled(640, 360)
    assert half.fx == pytest.approx(back.fx / 2) and half.cx == pytest.approx(back.cx / 2)
    assert "few" in " ".join(verdict(cam)) or "Only" in " ".join(verdict(cam))
    g = Camera.guess()
    assert not g.calibrated and g.focal_sigma == 0.10 and g.fx == pytest.approx(640 / math.tan(math.radians(35)))


def test_mount_from_the_board_on_a_wall():
    true = Mount(0.32, 0.01, 0.36, tilt=3.0, roll=0.5, pan=-0.6)
    board = charuco_board()
    cols, rows = board.getChessboardSize()
    sq = board.getSquareLength()
    # The board on a wall 1.0 m ahead of the robot's centre, its centre 0.40 m above the floor.
    R = np.array([[0.0, 0.0, 1.0], [-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]])   # board right, down, into the wall, in robot axes
    T_robot_board = make_T(R, np.array([1.0, 0.0, 0.40]) - R @ np.array([cols * sq / 2, rows * sq / 2, 0]))
    img = render_board(LENS, inv_T(true.T_robot_cam) @ T_robot_board, board, noise=2.0, blur_px=0.6, rng=np.random.default_rng(2))
    m = mount_from_board(img, LENS, distance=1.0, height=0.40)
    assert m is not None and m.measured
    assert (m.forward, m.left, m.height) == pytest.approx((0.32, 0.01, 0.36), abs=0.01)
    assert (m.tilt, m.roll, m.pan) == pytest.approx((3.0, 0.5, -0.6), abs=0.5)
    assert mount_from_board(np.full((720, 1280), 128, np.uint8), LENS, distance=1.0, height=0.4) is None


# -- the floor map and the bench run -----------------------------------------------------

@pytest.fixture
def small_map(tmp_path):
    """An L-shaped corridor 2 m wide, drawn here. The real scan's map is not in git."""
    h, w, res = 240, 280, 0.05
    img = np.full((h, w), 205, np.uint8)                       # not seen
    cv2.rectangle(img, (20, 20), (259, 59), 254, -1)           # 12 m along the top
    cv2.rectangle(img, (20, 20), (59, 219), 254, -1)           # 10 m down the left
    walls = cv2.dilate((img == 254).astype(np.uint8), np.ones((3, 3), np.uint8)) - (img == 254)
    img[walls > 0] = 0
    cv2.imwrite(str(tmp_path / "room.png"), img)
    (tmp_path / "room.yaml").write_text(f"image: room.png\nresolution: {res}\norigin: [-1.0, -2.0, 0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n")
    return tmp_path / "room.yaml"


def test_map_cells_and_metres_by_hand(small_map):
    g = Grid.load(small_map)
    # Origin (-1, -2) is the lower-left corner of the picture; the picture is 240 rows high.
    # Row 239 (the bottom row), column 0: the cell's centre is half a cell in from the corner.
    assert g.xy(239, 0) == pytest.approx((-0.975, -1.975))
    # Row 0 is the top: y = -2 + 240 * 0.05 - 0.025.
    assert g.xy(0, 0) == pytest.approx((-0.975, 9.975))
    assert g.cell(-0.975, 9.975) == (0, 0) and g.cell(1.01, 8.99) == (20, 40)
    assert g.free[40, 100] and g.occupied[19, 100] and not g.free[150, 150] and not g.occupied[150, 150]
    # A wall is in the way between the two arms; along one arm the view is clear.
    assert g.sees(1.0, 8.0, 10.0, 8.0) and not g.sees(1.0, 1.0, 10.0, 8.0)
    hit = g.ray(1.0, 8.0, math.pi / 2, 5.0)                 # up the picture: the top wall, y = 9.0
    assert hit[1] == pytest.approx(9.0, abs=0.06)


def test_missing_map_gives_a_clear_error(tmp_path, capsys):
    with pytest.raises(FileNotFoundError, match="not in git"):
        Grid.load(tmp_path / "nothing.yaml")
    assert cli.main(["bench", "--map", str(tmp_path / "nothing.yaml"), "--out", str(tmp_path)]) == 1
    assert "no floor map" in capsys.readouterr().err


def test_route_stays_on_free_floor_and_tags_sit_on_walls_facing_it(small_map):
    g = Grid.load(small_map)
    path = route(g, None)
    length = np.linalg.norm(np.diff(path, axis=0), axis=1).sum()
    assert 15 < length < 25
    assert all(g.free[g.cell(x, y)] for x, y in path)
    tm = place_tags(g, path, spacing=3.0)
    assert len(tm.tags) >= 3
    for t in tm.tags.values():
        r, c = g.cell(t.x - 0.08 * math.cos(math.radians(t.facing)), t.y - 0.08 * math.sin(math.radians(t.facing)))
        assert g.occupied[r - 1:r + 2, c - 1:c + 2].any()                        # a wall is right behind it
        r, c = g.cell(t.x + 0.3 * math.cos(math.radians(t.facing)), t.y + 0.3 * math.sin(math.radians(t.facing)))
        assert g.free[r, c]                                                       # and floor in front


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_bench_run_tags_beat_odometry_alone(small_map, tmp_path):
    out = tmp_path / "out"
    res = run(small_map, out, sim=Sim(seed=3, fps=4.0), log=lambda *_: None)
    assert Path(res["picture"]).exists() and cv2.imread(res["picture"]).shape[1] > 800
    assert json.loads((out / "bench-run.json").read_text())["cases"].keys() == res["cases"].keys()
    assert TagMap.load(out / "bench-tags.yaml").tags
    cal = res["cases"]["calibrated"]
    assert cal["fixes_accepted"] > 20
    assert cal["odometry_only"]["end_m"] > 0.5                       # the simulated odometry does drift
    assert cal["with_tags"]["mean_m"] < 0.2                          # 0.10 m when this was written
    assert cal["with_tags"]["mean_m"] < 0.4 * cal["odometry_only"]["mean_m"]
    assert cal["share_of_time_true_error_within_3_sigma"] > 0.9      # and the filter knows how good it is
    rough = res["cases"]["not calibrated"]
    assert rough["with_tags"]["mean_m"] < rough["odometry_only"]["mean_m"]
    # A lens guess that is 33 % off: clearly worse than calibrated, and the filter is too sure of itself.
    bad = res["cases"]["bad lens guess"]
    assert bad["with_tags"]["mean_m"] > 2 * cal["with_tags"]["mean_m"]
    assert bad["share_of_time_true_error_within_3_sigma"] < 0.9
