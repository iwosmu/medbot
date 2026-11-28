"""Where the robot is on the map: the phone's pose (src/medbot/phonepose.py), as the page shows it.

Planned second provider: the robot's own odometry (another branch), behind the same tool.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from ..api import Call, Plugin, Resource, Status, Tool


class Position(BaseModel):
    state: Literal["live", "stale", "unavailable"]  # stale: the newest pose is older than 0.5 s
    reason: str | None = None  # why it is not live
    frame: Literal["map"] = "map"
    x: float | None = None  # metres on the floor map
    y: float | None = None
    heading: float | None = None  # radians from +x toward +y
    age_s: float | None = None
    tracking: str | None = None  # ARKit's: normal, limited:..., not_available
    placed_by: Literal["saved_place", "operator"] | None = None
    source: Literal["phone"] = "phone"


WHY = {
    "map_has_no_place": "the map is not from our app: the operator must set 'The phone is here' on the page",
    "place_frame_unusable": "the map's saved place cannot be used",
    "scan_not_in_saved_place": "the scan was exported without a saved place: the operator must place the phone",
    "place_not_found": "the phone has not found its saved place yet",
    "other_place": "the phone is in another saved place than the map",
}


def now(call: Call) -> Position:
    """The robot's position on the floor map, from the phone on it, with its age and tracking state."""
    phone = call.ctx.services.get("phone")
    if phone is None:
        return Position(state="unavailable", reason="medbot runs without --phone-pose: no phone is heard")
    s = phone.snapshot()
    if s["state"] == "waiting":
        return Position(state="unavailable", reason="no pose from the phone yet")
    age = None if s["age"] is None else round(s["age"], 3)
    if s["pose"] is None:
        why = WHY.get(s.get("not_placed_why") or "", "the phone is not placed on the map")
        return Position(state="unavailable", reason=why, age_s=age, tracking=s["track"])
    stale = s["state"] == "stale"
    pose = s["pose"]
    return Position(
        state="stale" if stale else "live", reason="no pose for more than 0.5 s" if stale else None,
        x=round(pose["x"], 3), y=round(pose["y"], 3), heading=round(pose["heading"], 4), age_s=age, tracking=s["track"],
        placed_by="saved_place" if s["placed_by"] == "place" else "operator",
    )  # fmt: skip


def check(ctx, state) -> Status:
    if ctx.services.get("phone") is None:
        return Status("unavailable", "medbot runs without --phone-pose")
    return Status("live")


plugin = Plugin(
    name="position",
    version="0.1.0",
    summary="Where the robot is on the floor map, from the phone fixed to it (ARKit), with age and tracking state",
    issue=7,
    owner="iwosmu",
    scopes={"position:read": "read the robot's position on the map"},
    tools=[Tool("position.get", now, scope="position:read", summary="The robot's position on the floor map, with its age and tracking state", robot=True)],
    resources=[Resource("now", now, scope="position:read", summary="The robot's position now", robot=True)],
    check=check,
)
