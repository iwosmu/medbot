"""Incidents, the mission log and the laptop's wifi signal (docs/panel/CONTRACTS.md §5).

store.py  the log: an append-only JSONL file, and the incidents its events add up to
folder.py the data folder: one medbot holds it at a time, and each map's log has a folder of its own in it
api.py    the routes, and mount(app, ctx), which also sets ctx.emit, ctx.access_point and ctx.blocked
wifi.py   the probe behind GET /api/wifi

Standard library only, and nothing here can reach the robot.
"""

from .api import mount
from .folder import InUse
from .store import STATUSES, TYPES, Store

__all__ = ["STATUSES", "TYPES", "InUse", "Store", "mount"]
