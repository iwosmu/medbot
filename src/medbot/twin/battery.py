"""The battery model: watts = standing + per m/s walking. Every number is an assumption (params.py).

No clock: the caller says how long the robot stood or walked.
"""

from __future__ import annotations

from . import params


class Battery:
    def __init__(self, capacity_wh: float = params.BATTERY_CAPACITY_WH, standing_w: float = params.BATTERY_STANDING_W, walking_w_per_mps: float = params.BATTERY_WALKING_W_PER_MPS):
        self.capacity_wh = capacity_wh
        self.standing_w = standing_w
        self.walking_w_per_mps = walking_w_per_mps
        self.used_wh = 0.0  # since the start, when it was full

    def watts(self, v: float) -> float:
        return self.standing_w + self.walking_w_per_mps * abs(v)

    def use(self, v: float, dt: float) -> None:
        """dt seconds at v m/s. It stops at empty; the twin walks on, there is no stop for that."""
        self.used_wh = min(self.capacity_wh, self.used_wh + self.watts(v) * dt / 3600.0)

    @property
    def pct(self) -> float:
        return 100.0 * (self.capacity_wh - self.used_wh) / self.capacity_wh

    def report(self, v: float) -> dict:
        """What the page shows: percent, watts now, minutes left at these watts, watt-hours used."""
        watts = self.watts(v)
        left_wh = self.capacity_wh - self.used_wh
        return {"pct": round(self.pct, 1), "watts": round(watts), "eta_min": round(60.0 * left_wh / watts), "used_wh": round(self.used_wh, 2), "source": "sim"}
