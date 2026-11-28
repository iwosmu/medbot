"""Lead to safety: the robot leads a person who can walk to the nearest way out (docs/lead.md).

  exits.py    the ways out of the map: the exits and entries of <map stem>.places.json
  machine.py  the state machine: every rule of a lead in one place; no clock, no robot, no sockets
  real.py     the real robot's lead, behind --allow-lead: legs and turns of nav.walk.RealWalk
  The simulated lead is twin/lead.py.
"""
