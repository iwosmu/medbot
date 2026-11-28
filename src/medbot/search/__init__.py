"""A search mission: sweep a room, find a person, report the find from where the link is good (docs/search.md).

  locate.py  where on the map a person seen in the picture is, with an error radius; one person seen in
             many frames is one find
  sweep.py   where to stand and look so the camera sees the room's floor (viewpoints, line of sight)
  ret.py     where to go to report: the nearest place with a good signal, or the start
  real.py    the same mission for the real robot through nav.walk.RealWalk (--allow-search): wired, not run

The simulated mission is in twin/search.py: the panel's "Search this room".
"""
