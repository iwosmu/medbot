"""Where a person seen in the camera picture is on the map, and how sure that is.

From the robot's pose on the map, the box's bearing in the picture and a range:

* the phone's depth reading straight ahead ("front"), when the box is near the middle of the picture
  (within CENTRE_DEG of it): the phone looks where the camera looks;
* else the box's foot point on the floor: the lowest row of the box is where the person meets the floor,
  and with the camera's height above the floor that row's angle below the horizon gives the distance.

The camera's numbers are ASSUMED until measured on Cerber: its field of view, that it looks level, where
it sits on the body. Each is in `Camera` with its own uncertainty, and the error radius is built from them:
the range's error (the foot row and the pitch moved by their uncertainty), the sideways error (the bearing's
error at that range), the pose's error, and half a body (the box's foot is the near edge of a lying person,
whose middle is farther). The radius is not a probability: it is where the person is if each assumption is
off by no more than its uncertainty.

One person seen in many frames is one find (`Finds`): a new sighting within JOIN_M, or within the two
radii, of a find is the same person. The place is the mean weighted by 1 / radius^2. The radius is the
smallest single sighting's, not less: the sightings share the same assumed camera and pose, so their
errors are not independent and do not average away.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

CENTRE_DEG = 10.0  # a box whose middle is this close to the picture's middle may take the phone's depth reading
BODY_M = 0.5  # half a lying body: the box's foot is the near edge
DEPTH_ERR_M = 0.15  # the phone's "front" is the nearest thing straight ahead; ASSUMED it is the person
MAX_RANGE_M = 8.0  # a sighting farther than this is too uncertain to place
HORIZON_MARGIN_DEG = 1.0  # a foot row this close to the horizon or above it gives no range
JOIN_M = 1.0  # sightings closer than this are one person
CONFIRM = 3  # a find counts after this many sightings


@dataclass(frozen=True)
class Camera:
    """Cerber's front camera. ASSUMED values, each with its uncertainty, until measured on the robot."""

    hfov_deg: float = 90.0  # ASSUMED: horizontal field of view (wide-angle; the picture looks wide)
    height_m: float = 0.45  # standing: about 45 cm above the floor (the user's measure); 0.25 lying
    pitch_deg: float = 0.0  # ASSUMED: the camera looks level; positive is down
    forward_m: float = 0.30  # ASSUMED: the camera is this far ahead of the body's centre
    hfov_err_deg: float = 10.0  # ASSUMED uncertainty of hfov_deg
    pitch_err_deg: float = 3.0  # ASSUMED: the body pitches as it walks, and the mount is not measured
    pixel_err: float = 6.0  # ASSUMED: how far a box's edge is from the person's, in pixels of a 900-wide picture

    def focal(self, width: float) -> float:
        """The focal length in pixels for a picture this wide (a pinhole camera)."""
        return (width / 2) / math.tan(math.radians(self.hfov_deg) / 2)

    def lying(self) -> Camera:
        """The same camera with the robot lying down: about 25 cm above the floor."""
        return Camera(self.hfov_deg, 0.25, self.pitch_deg, self.forward_m, self.hfov_err_deg, self.pitch_err_deg, self.pixel_err)


def bearing(cam: Camera, cx: float, width: float) -> float:
    """Radians to the left of where the camera looks, for a picture column."""
    return math.atan2(width / 2 - cx, cam.focal(width))


def foot_range(cam: Camera, y: float, width: float, height: float, pitch_deg: float | None = None) -> float | None:
    """Metres along the floor from the camera to where a picture row meets the floor; None at or above the horizon."""
    pitch = cam.pitch_deg if pitch_deg is None else pitch_deg
    below = math.radians(pitch) + math.atan2(y - height / 2, cam.focal(width))
    if below <= math.radians(HORIZON_MARGIN_DEG):
        return None
    return cam.height_m / math.tan(below)


@dataclass(frozen=True)
class Sighting:
    """One person in one picture, placed on the map."""

    x: float
    y: float
    radius: float  # metres
    range_m: float
    bearing: float  # radians, to the left of where the camera looks
    how: str  # "depth": the phone's depth reading; "foot": the box's foot on the floor; "cut": the feet are below the picture
    score: float = 0.0

    def as_dict(self) -> dict:
        return {"x": round(self.x, 3), "y": round(self.y, 3), "radius": round(self.radius, 2), "range_m": round(self.range_m, 2),
                "bearing_deg": round(math.degrees(self.bearing), 1), "how": self.how, "score": round(self.score, 3)}  # fmt: skip


def place(pose: tuple[float, float, float], box, size: tuple[int, int], cam: Camera = Camera(), front_m: float | None = None, pose_err_m: float = 0.2) -> Sighting | None:
    """A box (x0, y0, x1, y1, score: detect.person.Box) seen from pose (x, y, yaw on the map) in a picture of size (w, h).

    None when the picture gives no range: the foot row is at or above the horizon and there is no depth reading.
    """
    w, h = size
    f = cam.focal(w)
    cx = (box.x0 + box.x1) / 2
    b = bearing(cam, cx, w)
    px = pixels = cam.pixel_err * w / 900  # the error is set for a 900-wide picture
    if front_m is not None and abs(b) <= math.radians(CENTRE_DEG) and 0 < front_m <= MAX_RANGE_M:
        r, r_err, how = front_m, DEPTH_ERR_M, "depth"
    else:
        cut = box.y1 >= h - 1 - px  # the box reaches the picture's bottom: the feet are below it, the person nearer
        r = foot_range(cam, box.y1, w, h)
        if r is None:
            return None
        if cut:
            r, r_err, how = r / 2, r / 2, "cut"  # anywhere from the camera to the bottom row's floor
        else:
            ends = [foot_range(cam, box.y1 + dy, w, h, cam.pitch_deg + dp) for dy in (-pixels, pixels) for dp in (-cam.pitch_err_deg, cam.pitch_err_deg)]
            far = MAX_RANGE_M * 2 if any(e is None for e in ends) else max(ends)
            r_err, how = max(abs(far - r), abs(r - min(e for e in ends if e is not None))), "foot"
        if r > MAX_RANGE_M:
            return None
    b_err = abs(b) * cam.hfov_err_deg / cam.hfov_deg + math.atan2(px, f)
    radius = math.sqrt(r_err**2 + (r * b_err) ** 2 + pose_err_m**2 + BODY_M**2)
    x0, y0, yaw = pose
    cx_m, cy_m = x0 + cam.forward_m * math.cos(yaw), y0 + cam.forward_m * math.sin(yaw)
    return Sighting(cx_m + r * math.cos(yaw + b), cy_m + r * math.sin(yaw + b), radius, r, b, how, getattr(box, "score", 0.0))


@dataclass
class Find:
    """One person, from one or more sightings."""

    id: int
    x: float
    y: float
    radius: float
    seen: int = 1
    weight: float = 0.0
    sightings: list[Sighting] = field(default_factory=list, repr=False)

    @property
    def how(self) -> str:
        """How the range of its best sighting (the smallest radius) was found: depth, foot or cut."""
        return min(self.sightings, key=lambda s: s.radius).how if self.sightings else "foot"

    def as_dict(self) -> dict:
        return {"id": self.id, "x": round(self.x, 3), "y": round(self.y, 3), "radius": round(self.radius, 2), "seen": self.seen, "how": self.how}


class Finds:
    """Sightings to finds: the same person seen again is the same find."""

    def __init__(self, join_m: float = JOIN_M, confirm: int = CONFIRM):
        self.join_m, self.confirm = join_m, confirm
        self.items: list[Find] = []

    def add(self, s: Sighting) -> tuple[Find, bool]:
        """Add a sighting. Returns its find, and True when this sighting is the one that confirms it."""
        near = [(math.dist((f.x, f.y), (s.x, s.y)), f) for f in self.items]
        near = [(d, f) for d, f in near if d <= max(self.join_m, min(f.radius, s.radius))]
        wt = 1 / s.radius**2
        if not near:
            f = Find(len(self.items) + 1, s.x, s.y, s.radius, 1, wt, [s])
            self.items.append(f)
            return f, self.confirm <= 1
        _, f = min(near, key=lambda p: p[0])
        f.x = (f.x * f.weight + s.x * wt) / (f.weight + wt)
        f.y = (f.y * f.weight + s.y * wt) / (f.weight + wt)
        f.weight += wt
        f.radius = min(f.radius, s.radius)
        f.seen += 1
        f.sightings.append(s)
        return f, f.seen == self.confirm

    def confirmed(self) -> list[Find]:
        return [f for f in self.items if f.seen >= self.confirm]
