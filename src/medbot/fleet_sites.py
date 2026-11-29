"""Registered public venues for fleet research. Their map pins are independent of odometry."""

import math
import time
from dataclasses import dataclass

from .fleet_calendar import DELTA_ADDRESS, DELTA_CAMPUS, DELTA_FACTS
from .lite3 import FullStick


@dataclass(frozen=True)
class PublicPlace:
    venue: str
    latitude: float
    longitude: float
    address: str
    visitor_url: str
    coordinate_source: str
    point_description: str


# CODE's visitor directions link places its shared Delta Campus address at this pin.
DELTA = PublicPlace(
    DELTA_CAMPUS, 52.4799051, 13.4394434, DELTA_ADDRESS, DELTA_FACTS,
    "https://code.berlin/en/university/directions/", "shared campus address pin",
)

# The two Berlin.de venue pages publish ADR_LOCATION in their "Show on map" link.
FUTURIUM = PublicPlace(
    "Futurium",
    52.5241,
    13.3743,
    "Alexanderufer 2, 10117 Berlin",
    "https://futurium.de/en/accessibility",
    "https://www.berlin.de/en/tickets/search/venues/alexanderufer-2-4bbe8042-7ee3-42d1-865e-713f7a8b4b8d/",
    "museum address pin",
)
TEMPELHOFER_FELD = PublicPlace(
    "Tempelhofer Feld",
    52.4826,
    13.4064,
    "Columbiadamm 124, 10965 Berlin",
    "https://www.tempelhoferfeld.de/en/service-infos/plan-your-visit/",
    "https://www.berlin.de/en/tickets/search/venues/tempelhofer-feld-haupteingang-76cda0ee-04a0-41cc-a626-68bca813c7b6/",
    "Columbiadamm public entrance pin",
)
PUBLIC_PLACES = (DELTA, FUTURIUM, TEMPELHOFER_FELD)


@dataclass(frozen=True)
class Site:
    robot_id: str
    name: str
    place: PublicPlace | None
    scene: str
    simulated: bool

    @property
    def location(self):
        return self.place.venue if self.place else "Station planning scene"

    @property
    def latitude(self):
        return self.place.latitude if self.place else None

    @property
    def longitude(self):
        return self.place.longitude if self.place else None

    def public(self):
        return {
            "robot_id": self.robot_id,
            "name": self.name,
            "location": self.location,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "simulated": self.simulated,
            "scene": self.scene,
            "location_source": "Registered public venue pin" if self.place else None,
            "city": "Berlin" if self.place else None,
            "public_address": self.place.address if self.place else None,
            "visitor_url": self.place.visitor_url if self.place else None,
            "coordinate_source": self.place.coordinate_source if self.place else None,
        }


SITES = {
    site.robot_id: site
    for site in (
        Site("cerber", "Cerber 01", None, "overview", False),
        Site("cerber-02", "Cerber 02", FUTURIUM, "east-corridor", True),
        Site("cerber-03", "Cerber 03", TEMPELHOFER_FELD, "south-corridor", True),
    )
}


class SimulatedLink:
    """In-process substitute for a Lite3Link. It has no socket or hardware address."""

    full_stick = FullStick(0.3, 0.15, 0.5)
    relay = False
    heard = None
    quality = None  # no watchdog acknowledgements on an in-process link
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
