"""The bench run: a simulated walk on the real scan's map, with drifting odometry and drawn tags.

Nothing here comes from the robot. The walk, the odometry drift, the camera, its
wobble and the pictures of the tags are all simulated; the pictures pass through
H.264 like the robot's stream does. The estimator is the real code, and it is
never shown the true pose: it gets a start pose, odometry increments, and pictures.
"""

from __future__ import annotations

import heapq
import json
import math
import shutil
import subprocess
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import cv2
import numpy as np

from .camera import Camera
from .frames import Mount, T_map_robot, wrap
from .fusion import NOISE, OdomIncrement, PoseFilter
from .localizer import Localizer
from .render import render
from .stream import frames
from .tagmap import Tag, TagMap


# -- the floor map -------------------------------------------------------------

@dataclass
class Grid:
    free: np.ndarray       # [row, col], row 0 at the top of the picture
    occupied: np.ndarray
    res: float
    x0: float              # the map's lower-left corner
    y0: float
    gray: np.ndarray

    @classmethod
    def load(cls, yaml_path: str | Path) -> "Grid":
        import yaml

        yaml_path = Path(yaml_path)
        if not yaml_path.exists():
            raise FileNotFoundError(
                f"no floor map at {yaml_path}. The scan's map is not in git (it shows a real place). "
                "Copy scan-13-19-42.yaml and .png into maps/, or give another one with --map.")
        from ..files import MB, checked, read_text

        d = yaml.safe_load(read_text(yaml_path, (".yaml", ".yml"), MB))
        picture = checked(yaml_path.parent / d["image"], (".png", ".pgm"), 64 * MB)  # map_server's rule: next to the YAML file
        gray = cv2.imread(str(picture), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            raise FileNotFoundError(f"cannot read the map picture {d['image']} next to {yaml_path}")
        p = gray.astype(float) / 255.0 if d.get("negate", 0) else (255.0 - gray) / 255.0
        return cls(p < d["free_thresh"], p > d["occupied_thresh"], float(d["resolution"]), float(d["origin"][0]), float(d["origin"][1]), gray)

    def cell(self, x: float, y: float) -> tuple[int, int]:
        return int(self.free.shape[0] - 1 - math.floor((y - self.y0) / self.res)), int(math.floor((x - self.x0) / self.res))

    def xy(self, row: float, col: float) -> tuple[float, float]:
        return self.x0 + (col + 0.5) * self.res, self.y0 + (self.free.shape[0] - 1 - row + 0.5) * self.res

    def inside(self, r: int, c: int) -> bool:
        return 0 <= r < self.free.shape[0] and 0 <= c < self.free.shape[1]

    def ray(self, x: float, y: float, angle: float, reach: float) -> tuple[float, float, float] | None:
        """Walk from (x, y) along angle. The first occupied cell's point and the distance to it, or None."""
        step = self.res / 2
        for i in range(1, int(reach / step)):
            px, py = x + math.cos(angle) * i * step, y + math.sin(angle) * i * step
            r, c = self.cell(px, py)
            if not self.inside(r, c):
                return None
            if self.occupied[r, c]:
                return px, py, i * step
        return None

    def sees(self, x: float, y: float, tx: float, ty: float, short: float = 0.12) -> bool:
        """Nothing occupied on the line from (x, y) to just in front of (tx, ty)."""
        d = math.hypot(tx - x, ty - y)
        if d <= short:
            return True
        f = np.arange(self.res / 2, d - short, self.res / 2) / d
        rows = (self.free.shape[0] - 1 - np.floor((y + (ty - y) * f - self.y0) / self.res)).astype(int)
        cols = np.floor((x + (tx - x) * f - self.x0) / self.res).astype(int)
        ok = (rows >= 0) & (rows < self.free.shape[0]) & (cols >= 0) & (cols < self.free.shape[1])
        return bool(ok.all()) and not bool(self.occupied[rows, cols].any())


def route(grid: Grid, waypoints: list[tuple[float, float]] | None, clearance: float = 0.4, max_length: float = 45.0) -> np.ndarray:
    """A path through free floor for the bench walk, as Nx2 map points every 5 cm.

    This is not medbot's planner (another package builds that). It only gives the
    simulated robot somewhere to walk: through the given waypoints, or else between
    the two free places that are farthest apart.
    """
    dist = cv2.distanceTransform(grid.free.astype(np.uint8), cv2.DIST_L2, 5) * grid.res
    ok = dist >= clearance
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ok.astype(np.uint8), connectivity=8)
    if n < 2:
        raise ValueError("the map has no free floor wide enough to walk on")
    ok = labels == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    cost = 1.0 + 3.0 * np.clip(1.0 - dist / 1.2, 0, 1)  # keep away from the walls
    moves = [(-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0), (-1, -1, 1.414), (-1, 1, 1.414), (1, -1, 1.414), (1, 1, 1.414)]

    def dijkstra(start, goal=None, plain=False):
        best = np.full(ok.shape, np.inf)
        prev: dict = {}
        best[start] = 0.0
        heap = [(0.0, start)]
        while heap:
            d, (r, c) = heapq.heappop(heap)
            if d > best[r, c]:
                continue
            if (r, c) == goal:
                break
            for dr, dc, w in moves:
                rr, cc = r + dr, c + dc
                if 0 <= rr < ok.shape[0] and 0 <= cc < ok.shape[1] and ok[rr, cc]:
                    nd = d + w * (1.0 if plain else cost[rr, cc])
                    if nd < best[rr, cc]:
                        best[rr, cc] = nd
                        prev[(rr, cc)] = (r, c)
                        heapq.heappush(heap, (nd, (rr, cc)))
        return best, prev

    def nearest(x, y):
        r, c = grid.cell(x, y)
        rows, cols = np.nonzero(ok)
        i = int(np.argmin((rows - r) ** 2 + (cols - c) ** 2))
        return int(rows[i]), int(cols[i])

    def far(best):
        b = np.where(np.isfinite(best), best, -1)
        return tuple(int(v) for v in np.unravel_index(np.argmax(b), b.shape))

    if waypoints:
        stops = [nearest(x, y) for x, y in waypoints]
    else:
        rows, cols = np.nonzero(ok)
        a = far(dijkstra((int(rows[0]), int(cols[0])), plain=True)[0])
        stops = [a, far(dijkstra(a, plain=True)[0])]
    cells_: list = []
    for s, g in zip(stops, stops[1:]):
        _, prev = dijkstra(s, g)
        leg = [g]
        while leg[-1] != s:
            leg.append(prev[leg[-1]])
        cells_ += leg[::-1]
    pts = np.array([grid.xy(r, c) for r, c in cells_])
    # Even spacing, then a moving average over 1.2 m to round the grid's corners.
    seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    s = np.arange(0, min(seg[-1], max_length), 0.05)
    pts = np.c_[np.interp(s, seg, pts[:, 0]), np.interp(s, seg, pts[:, 1])]
    k = 25
    pad = np.r_[np.repeat(pts[:1], k // 2, axis=0), pts, np.repeat(pts[-1:], k // 2, axis=0)]
    win = np.hanning(k + 2)[1:-1]
    win /= win.sum()
    return np.c_[np.convolve(pad[:, 0], win, "valid"), np.convolve(pad[:, 1], win, "valid")]


def place_tags(grid: Grid, path: np.ndarray, spacing: float = 3.0, size: float = 0.16, height: float = 0.35) -> TagMap:
    """Put tags on walls the way the guide says, so that the walk keeps one in view.

    Every straight piece of wall near the path is a candidate. The tag that the
    walking robot would see from the most places not yet covered is taken first,
    then the next, until there is about one tag for each `spacing` metres of walk.
    """
    seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    idx = np.searchsorted(seg, np.arange(0, seg[-1], 0.25))
    spots = path[idx]
    ahead = path[np.minimum(idx + 10, len(path) - 1)] - path[np.maximum(idx - 10, 0)]
    heading = np.arctan2(ahead[:, 1], ahead[:, 0])
    # Wall cells that touch free floor, thinned to one each 25 cm or so.
    edge = grid.occupied & (cv2.dilate(grid.free.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
    rows, cols = np.nonzero(edge)
    keep = (rows % 5 == 0) | (cols % 5 == 0)
    k = int(0.4 / grid.res)
    cands = []
    for r0, c0 in zip(rows[keep], cols[keep]):
        hx, hy = grid.xy(r0, c0)
        d = np.hypot(spots[:, 0] - hx, spots[:, 1] - hy)
        if d.min() > 4.0:
            continue
        rr, cc = np.nonzero(grid.occupied[max(r0 - k, 0):r0 + k + 1, max(c0 - k, 0):c0 + k + 1])
        if len(rr) < 8:
            continue
        pts = np.array([grid.xy(r + max(r0 - k, 0), c + max(c0 - k, 0)) for r, c in zip(rr, cc)])
        mean = pts.mean(axis=0)
        w, v = np.linalg.eigh(np.cov((pts - mean).T))
        if w[0] > 0.05 ** 2 or w[1] < 0.15 ** 2:  # not one straight piece of wall
            continue
        near = spots[int(np.argmin(d))]
        normal = v[:, 0] if v[:, 0] @ (near - mean) > 0 else -v[:, 0]
        x, y = np.array([hx, hy]) - ((np.array([hx, hy]) - mean) @ normal) * normal + normal * 0.04
        # From which places on the walk is this tag in the picture, near enough and not too oblique?
        to = np.c_[x - spots[:, 0], y - spots[:, 1]]
        rng_ = np.hypot(to[:, 0], to[:, 1])
        bearing = np.abs((np.arctan2(to[:, 1], to[:, 0]) - heading + np.pi) % (2 * np.pi) - np.pi)
        oblique = np.arccos(np.clip(-(to @ normal) / np.maximum(rng_, 1e-6), -1, 1))
        can = (rng_ > 0.8) & (rng_ < 3.8) & (bearing < math.radians(31)) & (oblique < math.radians(62))
        seen = {int(i) for i in np.nonzero(can)[0] if grid.sees(spots[i, 0], spots[i, 1], x, y)}
        if len(seen) >= 2:
            cands.append((float(x), float(y), math.degrees(math.atan2(normal[1], normal[0])), seen))
    out: list[Tag] = []
    covered: set[int] = set()
    want = max(2, int(round(seg[-1] / spacing)))
    while cands and len(out) < want:
        best = max(cands, key=lambda c: len(c[3] - covered))
        if len(best[3] - covered) < 2:
            break
        out.append(Tag(len(out), size, best[0], best[1], height, round(best[2], 1)))
        covered |= best[3]
        cands = [c for c in cands if math.hypot(c[0] - best[0], c[1] - best[1]) >= 1.5]
    return TagMap({t.id: t for t in out}, "tag36h11")


# -- the simulated robot ---------------------------------------------------------

@dataclass(frozen=True)
class Sim:
    """What the simulated robot and its camera do. Guesses, not measurements of Cerber."""

    seed: int = 7
    speed: float = 0.3              # m/s, medbot's full stick
    turn_rate: float = 0.5          # rad/s at most
    odom_hz: float = 20.0
    fps: float = 5.0                # pictures per second given to the detector
    latency: float = 0.25           # s from the lens to the filter
    # Odometry drift: it reads 3 % long, turns by itself 0.35 deg each metre, and is noisy.
    odom_scale: float = 1.03
    odom_yaw_per_m: float = math.radians(0.35)
    odom_turn_scale: float = 1.03
    odom_xy_noise: float = 0.02     # m per root metre
    odom_yaw_noise: float = math.radians(0.5)  # per root metre
    # The body while walking: the camera nods, rolls and bobs.
    pitch_deg: float = 1.5
    roll_deg: float = 1.5
    bob_m: float = 0.005
    exposure_s: float = 0.008
    pixel_noise: float = 3.0
    tag_place_sigma: float = 0.02   # m: how far each real tag is from its place in the tag map
    tag_facing_sigma: float = 2.0   # deg
    bitrate: str = "2M"
    start_error: tuple = (0.08, -0.05, math.radians(3.0))  # the operator's start pose is a little off


TRUE_CAMERA = Camera(1280, 720, 880.0, 882.0, 652.0, 349.0, (-0.30, 0.10, 0.0008, -0.0005, 0.0), calibrated=True, note="the simulated lens")
TRUE_MOUNT = Mount(0.32, 0.01, 0.36, tilt=3.0, roll=0.5, pan=-0.6, measured=True)

# What the estimator is given, in the two cases the docs speak of.
CASES = {
    "calibrated": (
        Camera(1280, 720, 883.5, 885.0, 653.5, 350.0, (-0.295, 0.095, 0.0006, -0.0004, 0.0), focal_sigma=0.01, calibrated=True, note="as a good calibration would give"),
        Mount(0.31, 0.0, 0.355, tilt=2.6, roll=0.0, pan=0.0, measured=True),
    ),
    "not calibrated": (Camera.guess(1280, 720, 70.0), Mount()),       # a lucky guess: the focal length is 4 % off
    "bad lens guess": (Camera.guess(1280, 720, 95.0), Mount()),       # an unlucky one: 33 % off
}


def trajectory(path: np.ndarray, sim: Sim) -> tuple[np.ndarray, np.ndarray]:
    """Times and true poses (x, y, yaw) at the odometry rate: along the path, facing where it goes."""
    d = np.diff(path, axis=0)
    yaw = np.unwrap(np.arctan2(d[:, 1], d[:, 0]))
    yaw = np.r_[yaw, yaw[-1]]
    seg = np.r_[0, np.linalg.norm(d, axis=1)]
    dt = np.maximum(seg / sim.speed, np.abs(np.r_[0, np.diff(yaw)]) / sim.turn_rate)
    t = np.cumsum(dt)
    ticks = np.arange(0, t[-1], 1.0 / sim.odom_hz)
    return ticks, np.c_[np.interp(ticks, t, path[:, 0]), np.interp(ticks, t, path[:, 1]), np.interp(ticks, t, yaw)]


def odometry(ticks: np.ndarray, poses: np.ndarray, sim: Sim, rng: np.random.Generator) -> list[OdomIncrement]:
    out = []
    for k in range(1, len(ticks)):
        a, b = poses[k - 1], poses[k]
        c, s = math.cos(a[2]), math.sin(a[2])
        dx, dy = c * (b[0] - a[0]) + s * (b[1] - a[1]), -s * (b[0] - a[0]) + c * (b[1] - a[1])
        dist = math.hypot(dx, dy)
        out.append(OdomIncrement(
            stamp=float(ticks[k]), source="legs",
            dx=dx * sim.odom_scale + rng.normal(0, sim.odom_xy_noise * math.sqrt(dist)),
            dy=dy * sim.odom_scale + rng.normal(0, sim.odom_xy_noise * math.sqrt(dist)),
            dyaw=(b[2] - a[2]) * sim.odom_turn_scale + sim.odom_yaw_per_m * dist + rng.normal(0, sim.odom_yaw_noise * math.sqrt(dist))))
    return out


def film(grid: Grid, ticks, poses, real_tags: list[Tag], sim: Sim, rng: np.random.Generator, video: Path) -> int:
    """Draw what the simulated camera sees along the walk, into an H.264 video. Returns the picture count."""
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is not installed; the bench run sends its pictures through H.264 with it (brew install ffmpeg)")
    cam = TRUE_CAMERA
    proc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{cam.width}x{cam.height}", "-r", f"{sim.fps:g}", "-i", "-",
         "-c:v", "libx264", "-preset", "veryfast", "-b:v", sim.bitrate, "-bf", "0", "-g", "30", "-pix_fmt", "yuv420p", str(video)],
        stdin=subprocess.PIPE)
    n = int(ticks[-1] * sim.fps)
    for i in range(n):
        t = i / sim.fps
        x, y, yaw = (np.interp(t, ticks, poses[:, j]) for j in range(3))
        yaw_rate = (np.interp(t + 0.05, ticks, poses[:, 2]) - np.interp(t - 0.05, ticks, poses[:, 2])) / 0.1
        pitch = math.radians(sim.pitch_deg) * math.sin(2 * math.pi * 2.0 * t)
        roll = math.radians(sim.roll_deg) * math.sin(2 * math.pi * 1.0 * t + 1.0)
        nod_rate = math.radians(sim.pitch_deg) * 2 * math.pi * 2.0 * abs(math.cos(2 * math.pi * 2.0 * t))
        T = T_map_robot(x, y, yaw, z=sim.bob_m * math.sin(2 * math.pi * 2.0 * t + 0.5), roll=roll, pitch=pitch) @ TRUE_MOUNT.T_robot_cam
        cx, cy = T[0, 3], T[1, 3]
        seen = [tg for tg in real_tags if math.hypot(tg.x - cx, tg.y - cy) < 8.0 and grid.sees(cx, cy, tg.x, tg.y)]
        blur = 0.5 + 0.3 * cam.fx * (abs(yaw_rate) + nod_rate) * sim.exposure_s
        proc.stdin.write(render(cam, T, seen, blur_px=blur, noise=sim.pixel_noise, rng=rng).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg could not write the bench video")
    return n


def run_case(ticks, poses, incs, reports, sim: Sim, start) -> dict:
    """Feed the filter as time passes: each increment at its time, each picture's fixes when they arrive, late."""
    loc_filter = PoseFilter(NOISE["legs"])
    alone = PoseFilter(NOISE["legs"])
    for f in (loc_filter, alone):
        f.reset(*start, stamp=0.0)
    queue = sorted(reports, key=lambda r: r.stamp)
    qi, results = 0, []
    fused, odo, sig, sig_alone = [start], [start], [loc_filter.estimate().sigma_xy], [alone.estimate().sigma_xy]
    for inc in incs:
        loc_filter.predict(inc)
        alone.predict(inc)
        while qi < len(queue) and queue[qi].stamp + sim.latency <= inc.stamp:
            results += [loc_filter.update_tag(f) for f in queue[qi].fixes]
            qi += 1
        e, a = loc_filter.estimate(), alone.estimate()
        fused.append((e.x, e.y, e.yaw))
        odo.append((a.x, a.y, a.yaw))
        sig.append(e.sigma_xy)
        sig_alone.append(a.sigma_xy)
    fused, odo = np.array(fused), np.array(odo)

    def err(est):
        d = np.linalg.norm(est[:, :2] - poses[:, :2], axis=1)
        y = np.abs([wrap(v) for v in est[:, 2] - poses[:, 2]])
        return d, np.degrees(y)

    ef, yf = err(fused)
    eo, yo = err(odo)
    num = lambda d, y: {"mean_m": round(float(d.mean()), 3), "rms_m": round(float(np.sqrt((d ** 2).mean())), 3), "max_m": round(float(d.max()), 3),
                        "end_m": round(float(d[-1]), 3), "yaw_mean_deg": round(float(y.mean()), 2), "yaw_max_deg": round(float(y.max()), 2)}
    dets = [d for r in reports for d in r.detections]
    why: dict = {}
    for d in dets:
        if d.rejected:
            key = d.rejected.split(":")[0]
            why[key] = why.get(key, 0) + 1
    return {
        "fused": fused, "odo": odo, "err_fused": ef, "err_odo": eo, "sigma": np.array(sig), "sigma_odo": np.array(sig_alone),
        "numbers": {
            "odometry_only": num(eo, yo), "with_tags": num(ef, yf),
            "pictures": len(reports), "pictures_with_a_usable_tag": sum(1 for r in reports if r.fixes),
            "tags_found": len(dets), "detections_not_used": why,
            "fixes_accepted": sum(r.accepted for r in results), "fixes_rejected": sum(not r.accepted for r in results),
            "fixes_with_the_tag_turn": sum(1 for r in reports for f in r.fixes if f.turn is not None),
            "share_of_time_true_error_within_3_sigma": round(float(np.mean(ef <= 3 * np.array(sig) + 1e-9)), 3),
            "sigma_xy_end_odometry_only_m": round(float(sig_alone[-1]), 3), "sigma_xy_mean_with_tags_m": round(float(np.mean(sig)), 3),
        },
    }


# -- the picture ---------------------------------------------------------------------

BLACK_, ORANGE, BLUE, GREEN = (30, 30, 30), (0, 94, 213), (178, 114, 0), (115, 158, 0)  # BGR


def picture(grid: Grid, path_true, cases: dict, tags: TagMap, ticks, out: Path, title: str) -> None:
    k = 3
    base = cv2.resize(cv2.cvtColor(grid.gray, cv2.COLOR_GRAY2BGR), None, fx=k, fy=k, interpolation=cv2.INTER_NEAREST)
    base = (255 - (255 - base) * 0.45).astype(np.uint8)  # the map, faded, so the lines stand out

    def px(x, y):
        return int(round((x - grid.x0) / grid.res * k)), int(round((grid.free.shape[0] - (y - grid.y0) / grid.res) * k))

    def line(img, pts, colour, thick):
        cv2.polylines(img, [np.array([px(x, y) for x, y in pts[:, :2]], np.int32)], False, colour, thick, cv2.LINE_AA)

    panels = []
    for name, c in cases.items():
        img = base.copy()
        for t in tags.tags.values():
            p = px(t.x, t.y)
            a = math.radians(t.facing)
            q = (int(p[0] + 22 * math.cos(a)), int(p[1] - 22 * math.sin(a)))
            cv2.line(img, p, q, GREEN, 2, cv2.LINE_AA)
            cv2.rectangle(img, (p[0] - 6, p[1] - 6), (p[0] + 6, p[1] + 6), GREEN, -1)
            cv2.putText(img, str(t.id), (q[0] + 3, q[1] + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.6, GREEN, 2, cv2.LINE_AA)
        line(img, c["odo"], ORANGE, 2)
        line(img, path_true, BLACK_, 4)
        line(img, c["fused"], BLUE, 2)
        cv2.circle(img, px(*path_true[0, :2]), 8, BLACK_, 2, cv2.LINE_AA)
        n = c["numbers"]
        allpts = np.array([px(x, y) for arr in (path_true, c["odo"], c["fused"]) for x, y in arr[:, :2]] + [px(t.x, t.y) for t in tags.tags.values()])
        x0, y0 = np.maximum(allpts.min(axis=0) - 70, 0)
        x1, y1 = np.minimum(allpts.max(axis=0) + 70, [img.shape[1], img.shape[0]])
        img = img[y0:y1, x0:x1]
        w = max(img.shape[1], 760)
        img = cv2.copyMakeBorder(img, 0, 0, 0, w - img.shape[1], cv2.BORDER_CONSTANT, value=(255, 255, 255))
        head = np.full((118, w, 3), 255, np.uint8)
        cv2.putText(head, f"Camera and mount: {name}", (12, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.7, BLACK_, 2, cv2.LINE_AA)
        rows = [(BLACK_, "true path (simulated walk; the circle is the start)"),
                (ORANGE, f"odometry only: mean error {n['odometry_only']['mean_m']:.2f} m, largest {n['odometry_only']['max_m']:.2f} m, at the end {n['odometry_only']['end_m']:.2f} m"),
                (BLUE, f"odometry + tags: mean error {n['with_tags']['mean_m']:.2f} m, largest {n['with_tags']['max_m']:.2f} m, at the end {n['with_tags']['end_m']:.2f} m"),
                (GREEN, f"tags ({len(tags.tags)}): {n['fixes_accepted']} fixes used, {n['fixes_rejected']} rejected, from {n['pictures']} pictures")]
        for i, (col, s) in enumerate(rows):
            cv2.line(head, (12, 46 + i * 20), (44, 46 + i * 20), col, 3, cv2.LINE_AA)
            cv2.putText(head, s, (52, 51 + i * 20), cv2.FONT_HERSHEY_SIMPLEX, 0.5, BLACK_, 1, cv2.LINE_AA)
        # Error over time.
        ph = 190
        plot = np.full((ph, w, 3), 255, np.uint8)
        top = max(float(c["err_odo"].max()), float(c["err_fused"].max()), 0.5)
        L, R, T, B = 56, w - 16, 14, ph - 30
        fx = lambda t: int(L + (R - L) * t / ticks[-1])
        fy = lambda e: int(B - (B - T) * min(e / top, 1.0))
        for g in np.arange(0, top + 1e-6, max(round(top / 4, 1), 0.1)):
            cv2.line(plot, (L, fy(g)), (R, fy(g)), (225, 225, 225), 1)
            cv2.putText(plot, f"{g:.1f} m", (6, fy(g) + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4, BLACK_, 1, cv2.LINE_AA)
        for arr, col in ((c["err_odo"], ORANGE), (c["err_fused"], BLUE)):
            cv2.polylines(plot, [np.array([(fx(t), fy(e)) for t, e in zip(ticks, arr)], np.int32)], False, col, 2, cv2.LINE_AA)
        cv2.polylines(plot, [np.array([(fx(t), fy(3 * e)) for t, e in zip(ticks, c["sigma"])], np.int32)], False, (200, 170, 120), 1, cv2.LINE_AA)
        cv2.putText(plot, f"position error over the walk ({ticks[-1]:.0f} s); thin line: 3 x the fused estimate's own sigma", (L, ph - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.45, BLACK_, 1, cv2.LINE_AA)
        panels.append(np.vstack([head, img, plot]))
    h = max(p.shape[0] for p in panels)
    panels = [cv2.copyMakeBorder(p, 0, h - p.shape[0], 0, 14, cv2.BORDER_CONSTANT, value=(255, 255, 255)) for p in panels]
    body = np.hstack(panels)
    cap = np.full((40, body.shape[1], 3), 255, np.uint8)
    cv2.putText(cap, title, (12, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.6, BLACK_, 1, cv2.LINE_AA)
    cv2.imwrite(str(out), np.vstack([cap, body]))


# -- the run -------------------------------------------------------------------------

def run(map_yaml: str | Path, out_dir: str | Path, *, sim: Sim = Sim(), waypoints=None, tag_map: TagMap | None = None, spacing: float = 3.0, max_length: float = 45.0, log=print) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(sim.seed)
    grid = Grid.load(map_yaml)
    path = route(grid, waypoints, max_length=max_length)
    tags = tag_map or place_tags(grid, path, spacing)
    if not tags.tags:
        raise ValueError("no wall found for a tag along the path; give a tag map with --tags")
    tags = replace(tags, map=str(map_yaml))
    tags.save(out_dir / "bench-tags.yaml", "# Tags the bench run put on the map by itself. No such tags hang in the real building.\n")
    # The real tags hang a little off their places in the tag map, as taped tags do.
    real = [replace(t, x=t.x + rng.normal(0, sim.tag_place_sigma), y=t.y + rng.normal(0, sim.tag_place_sigma), facing=t.facing + rng.normal(0, sim.tag_facing_sigma)) for t in tags.tags.values()]
    ticks, poses = trajectory(path, sim)
    incs = odometry(ticks, poses, sim, rng)
    length = float(np.linalg.norm(np.diff(path, axis=0), axis=1).sum())
    video = out_dir / "bench-camera.mp4"
    log(f"walk: {length:.1f} m in {ticks[-1]:.0f} s, {len(tags.tags)} tags; drawing the camera's pictures into {video} ...")
    n = film(grid, ticks, poses, real, sim, rng, video)
    start = tuple(float(v) for v in poses[0] + np.array(sim.start_error))
    cases, numbers = {}, {}
    for name, (camera, mount) in CASES.items():
        loc = Localizer(tags, camera, mount)
        reports = [loc.look(img, stamp) for stamp, img in frames(str(video))]
        if len(reports) != n:
            raise RuntimeError(f"{n} pictures went into the video and {len(reports)} came back")
        cases[name] = run_case(ticks, poses, incs, reports, sim, start)
        numbers[name] = cases[name]["numbers"]
        log(f"{name}: " + json.dumps(numbers[name]))
    pic = out_dir / "bench-run.png"
    picture(grid, poses, cases, tags, ticks, pic,
            f"medbot.localize bench run: simulated walk of {length:.0f} m on the scan's map, simulated camera through H.264. No picture from the robot. Seed {sim.seed}.")
    result = {"picture": str(pic.resolve()), "video": str(video.resolve()), "tag_map": str((out_dir / "bench-tags.yaml").resolve()),
              "map": str(map_yaml), "walk_m": round(length, 1), "walk_s": round(float(ticks[-1]), 1), "tags": len(tags.tags),
              "simulation": {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(sim).items()}, "cases": numbers}
    (out_dir / "bench-run.json").write_text(json.dumps(result, indent=2))
    return result
