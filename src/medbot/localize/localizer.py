"""Everything in one object: pictures and odometry in, the map pose out.

    loc = Localizer(TagMap.load("tags.yaml"), Camera.load("camera.yaml"), Mount.load("mount.yaml"))
    loc.set_pose(x, y, yaw)                  # the operator's start pose
    loc.odometry(OdomIncrement(...))         # from any one source, as it comes
    loc.frame(picture, stamp)                # from the camera, as it comes
    est = loc.estimate()                     # x, y, yaw, uncertainty, time, sources

Feed one odometry source at a time. Two at once would count every step twice;
SourcePicker chooses.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field

from .camera import Camera
from .frames import Mount
from .fusion import NOISE, Estimate, FixResult, OdomIncrement, OdomNoise, PoseFilter, TagFix
from .tagmap import TagMap


@dataclass
class FrameReport:
    stamp: float
    detections: list            # detect.Detection, the rejected ones too
    fixes: list[TagFix]
    results: list[FixResult]
    # Seen height of each tag minus its height in the tag map. Far from zero on every
    # tag: the mount's height or tilt is wrong.
    height_errors: dict[int, float] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "stamp": round(self.stamp, 3),
            "detections": [d.as_dict() for d in self.detections],
            "fixes": [{"tag": f.tag_id, "ahead": round(f.ahead, 3), "left": round(f.left, 3),
                       "turn_deg": None if f.turn is None else round(math.degrees(f.turn), 1),
                       "robot_on_map": None if f.pose_on_map is None else [round(f.pose_on_map[0], 3), round(f.pose_on_map[1], 3), round(math.degrees(f.pose_on_map[2]), 1)],
                       # No filter has seen the fix yet (look() without use()): no verdict.
                       **({} if r is None else {"accepted": r.accepted, "why_not": r.reason, "sigmas": round(r.distance, 2)})}
                      for f, r in zip(self.fixes, self.results or [None] * len(self.fixes))],
            "height_errors": {k: round(v, 3) for k, v in self.height_errors.items()},
        }


class SourcePicker:
    """Lets through one odometry source at a time: the first in the order that is alive.

    order: best first, e.g. ("arkit", "legs", "commanded"). A source is alive while
    its increments keep coming and it says it tracks (trust above min_trust).
    """

    def __init__(self, order: tuple[str, ...] = ("arkit", "legs", "commanded"), timeout: float = 0.5, min_trust: float = 0.3):
        self.order, self.timeout, self.min_trust = tuple(order), timeout, min_trust
        self._alive: dict[str, float] = {}
        self.current: str | None = None

    def accept(self, inc: OdomIncrement) -> bool:
        if inc.source not in self.order:
            return False
        if inc.trust >= self.min_trust:
            self._alive[inc.source] = inc.stamp
        else:
            self._alive.pop(inc.source, None)
        live = [s for s in self.order if inc.stamp - self._alive.get(s, -math.inf) <= self.timeout]
        self.current = live[0] if live else None
        return inc.source == self.current


class Localizer:
    def __init__(self, tags: TagMap, camera: Camera, mount: Mount, *, noise: OdomNoise | dict | None = None,
                 detector_options=None, picker: SourcePicker | None = None, tag_may_start: bool = False):
        from .detect import Detector, DetectorOptions  # OpenCV is loaded here, not on import

        self.tags, self.camera, self.mount = tags, camera, mount
        # tag_may_start: see PoseFilter. Off: set_pose() gives the start, a tag alone does not.
        self.filter = PoseFilter(noise if noise is not None else {**NOISE, "default": OdomNoise()}, tag_may_start=tag_may_start)
        self.detector = Detector(camera, detector_options or DetectorOptions(family=tags.family))
        self.picker = picker
        self._sizes = {t.id: t.size for t in tags.tags.values()}
        self._lock = threading.Lock()

    def set_pose(self, x: float, y: float, yaw: float, *, sigma_xy: float = 0.15, sigma_yaw: float = math.radians(8.0), stamp: float | None = None) -> None:
        with self._lock:
            self.filter.reset(x, y, yaw, sigma_xy=sigma_xy, sigma_yaw=sigma_yaw, stamp=stamp)

    def odometry(self, inc: OdomIncrement) -> bool:
        """One increment. False: it was not used (another source is the one in use)."""
        with self._lock:
            if self.picker is not None and not self.picker.accept(inc):
                return False
            self.filter.predict(inc)
            return True

    def look(self, image, stamp: float) -> FrameReport:
        """Find the tags and build the fixes, but do not use them yet."""
        from .pose import fixes_from_frame

        dets = self.detector.detect(image, self._sizes)
        fixes = fixes_from_frame(dets, self.tags, self.mount, self.camera, stamp)
        rep = FrameReport(stamp, dets, fixes, [])
        for d in dets:
            if d.rejected is None and d.T_cam_tag is not None:
                rep.height_errors[d.tag_id] = float((self.mount.T_robot_cam @ d.T_cam_tag)[2, 3] - self.tags.tags[d.tag_id].z)
        return rep

    def use(self, rep: FrameReport) -> FrameReport:
        with self._lock:
            rep.results = [self.filter.update_tag(f) for f in rep.fixes]
        return rep

    def frame(self, image, stamp: float) -> FrameReport:
        """One picture: find the tags, use the fixes. stamp: when the picture was taken."""
        return self.use(self.look(image, stamp))

    def estimate(self, now: float | None = None) -> Estimate:
        with self._lock:
            return self.filter.estimate(now)
