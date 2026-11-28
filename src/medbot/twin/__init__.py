"""The simulated Cerber: it walks the map by clicks and never enters an obstacle.

docs/panel/CONTRACTS.md §4 is what this package is built against.

  params.py    every number, each with where it comes from
  grid.py      where the robot may stand, and which of those places hang together
  planner.py   A* over the allowed cells, straight shortcuts, each line checked cell by cell
  follower.py  turn in place, walk straight
  body.py      the simulated body
  battery.py   the battery model          signal.py   the signal model
  sim.py       the twin itself: commands in, simulated time on, messages out
  recovery.py  a lost link: the robot's own watchdog (onboard/) on the twin's clock, between follower and body
  search.py    the simulated search, one mission with two starts: Search this room (a sweep) and
               Explore the building (explore.py: frontiers); a find becomes a simulated Injured person
  explore.py   where Explore the building walks next: the growing map and its frontiers
  api.py       the only file with sockets and a clock: the 20 Hz ticker, /ws/twin, the REST routes

The twin never moves the real robot: nothing here imports medbot.drive or
medbot.lite3, and tests/test_twin_proof.py reads the imports to see that.
"""

from .api import mount

__all__ = ["mount"]
