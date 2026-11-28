"""Incidents, the mission log and the laptop's wifi signal (docs/panel/CONTRACTS.md §5).

store.py  the log: an append-only JSONL file under the data folder, and the incidents its events add up to
api.py    the routes, and mount(app, ctx), which also sets ctx.emit and ctx.access_point
wifi.py   the probe behind GET /api/wifi

Standard library only, and nothing here can reach the robot.
"""

from .api import mount
from .store import STATUSES, TYPES, Store

__all__ = ["STATUSES", "TYPES", "Store", "mount"]
