"""Walk a path: turn in place towards the next point, then walk straight to it.

Turning never moves the body and walking never turns it, so its place is
always on one of the path's lines, and those were checked (planner.py).
No clock: each call gets the time step and answers with speeds.
"""

from __future__ import annotations

import math

from . import params
from .body import Pose, wrap

REACHED_M = 1e-9  # nearer than this to a point is on it
ALIGNED_RAD = 1e-9  # looking this exactly at the next point is looking at it


class Follower:
    def __init__(self, points: list[tuple[float, float]], v_max: float = params.V_MAX_MPS):
        self.points = points
        self.v_max = min(v_max, params.V_MAX_MPS)  # a lead walks slower (lead/machine.py); never faster
        self.next = 1  # the point walked to now; points[0] is where the walk began

    def _skip_reached(self, pose: Pose) -> None:
        while self.next < len(self.points) and math.hypot(self.points[self.next][0] - pose.x, self.points[self.next][1] - pose.y) < REACHED_M:
            self.next += 1

    def done(self, pose: Pose) -> bool:
        """Is the body on the last point?"""
        self._skip_reached(pose)
        return self.next >= len(self.points)

    def command(self, pose: Pose, dt: float) -> tuple[float, float]:
        """The speeds for the next dt seconds: (m/s forward, rad/s). (0, 0) at the end of the path."""
        if self.done(pose):
            return 0.0, 0.0
        tx, ty = self.points[self.next]
        way = math.hypot(tx - pose.x, ty - pose.y)
        turn = wrap(math.atan2(ty - pose.y, tx - pose.x) - pose.yaw)
        if abs(turn) > ALIGNED_RAD:  # turn in place; the last piece of the turn is smaller, to end exactly
            return 0.0, max(-params.W_MAX_RADPS, min(params.W_MAX_RADPS, turn / dt))
        # Straight on. The last step is shorter, to end on the point. The turn here is below
        # ALIGNED_RAD: it only takes out what the sums before left over.
        return min(self.v_max, way / dt), turn / dt

    def left(self, pose: Pose) -> tuple[float, float]:
        """What is left of the walk from here: (metres, radians of turning)."""
        metres = turning = 0.0
        x, y, yaw = pose.x, pose.y, pose.yaw
        for tx, ty in self.points[self.next :]:
            way = math.hypot(tx - x, ty - y)
            if way < REACHED_M:
                continue
            heading = math.atan2(ty - y, tx - x)
            turning += abs(wrap(heading - yaw))
            metres += way
            x, y, yaw = tx, ty, heading
        return metres, turning
