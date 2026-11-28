"""Registered public venues for fleet research. Their map pins are independent of odometry."""

import math
import time
from dataclasses import asdict, dataclass

from .fleet_calendar import DELTA_ADDRESS, DELTA_CAMPUS, DELTA_FACTS
from .lite3 import FullStick


@dataclass(frozen=True)
class Site:
    robot_id: str
    name: str
    location: str
    latitude: float
    longitude: float
    scene: str
    simulated: bool

    def public(self):
        campus = self.location == DELTA_CAMPUS
        return {
            **asdict(self),
            "location_source": "Registered campus pin"
            if campus
            else "Demo coordinates",
            "city": "Berlin",
            "public_address": DELTA_ADDRESS if campus else None,
            "visitor_url": DELTA_FACTS if campus else None,
        }


SITES = {
    site.robot_id: site
    for site in (
        Site("cerber", "Cerber 01", DELTA_CAMPUS, 52.480, 13.439, "overview", False),
        Site(
            "cerber-02",
            "Cerber 02",
            "Lustgarten",
            52.519,
            13.399,
            "east-corridor",
            True,
        ),
        Site(
            "cerber-03",
            "Cerber 03",
            "Park am Gleisdreieck",
            52.499,
            13.375,
            "south-corridor",
            True,
        ),
    )
}


class SimulatedLink:
    """In-process substitute for a Lite3Link. It has no socket or hardware address."""

    full_stick = FullStick(0.3, 0.15, 0.5)
    relay = False
    heard = None
    auto_mode = False
    last_error = None
    address = ("simulation", 0)

    def __init__(self):
        self._velocity = (0.0, 0.0, 0.0)
        self._pose = [0.0, 0.0, 0.0]
        self._last = time.monotonic()

    def pose(self):
        now = time.monotonic()
        dt = min(now - self._last, 0.31)
        self._last = now
        vx, vy, turn = self._velocity
        angle = self._pose[2]
        self._pose[0] = max(
            -8.0,
            min(
                8.0, self._pose[0] + (vx * math.cos(angle) - vy * math.sin(angle)) * dt
            ),
        )
        self._pose[1] = max(
            -6.0,
            min(
                6.0, self._pose[1] + (vx * math.sin(angle) + vy * math.cos(angle)) * dt
            ),
        )
        self._pose[2] += turn * dt
        return tuple(self._pose)

    def send(self, vx, vy, yaw):
        self.pose()
        self._velocity = (
            vx * self.full_stick.vx,
            vy * self.full_stick.vy,
            yaw * self.full_stick.yaw,
        )
        return True

    def stop(self):
        return self.send(0.0, 0.0, 0.0)

    def stand_sit(self):
        return True

    def close(self):
        self.stop()
