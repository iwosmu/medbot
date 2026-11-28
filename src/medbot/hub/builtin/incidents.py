"""The tags on the map (fire, casualty, hazard, ...), as the panel keeps them (docs/panel/CONTRACTS.md §5)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from ..api import Call, Plugin, Resource, Status, Tool

Kind = Literal["fire", "casualty", "hazard", "blocked", "access_point", "note"]
State = Literal["open", "confirmed", "resolved", "false_alarm"]


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Kind | None = None
    status: State | None = None


class Incident(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    type: str
    name: str = ""
    note: str = ""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    status: str = "open"
    outcome: str = ""
    created_at: str = ""
    updated_at: str = ""


class Incidents(BaseModel):
    incidents: list[Incident]


def listed(call: Call, q: Query) -> Incidents:
    """The incidents on the map, oldest first; optionally one type or one status."""
    store = call.ctx.services["hub"].store()
    found = [i for i in store.list_incidents() if (q.type is None or i.get("type") == q.type) and (q.status is None or i.get("status") == q.status)]
    return Incidents(incidents=[Incident.model_validate(i) for i in found])


def every(call: Call) -> Incidents:
    return listed(call, Query())


plugin = Plugin(
    name="incidents",
    version="0.1.0",
    summary="The tags on the map: fires, injured people, hazards, blocked paths, the access point, notes",
    issue=12,
    owner="iwosmu",
    scopes={"incidents:read": "read the incidents on the map", "incidents:write": "make and change incidents (no tool yet)"},
    tools=[Tool("incidents.list", listed, scope="incidents:read", summary="The incidents on the map, oldest first; optionally one type or one status")],
    resources=[Resource("all", every, scope="incidents:read", summary="Every incident on the map")],
    planned=["incidents.create"],
    check=lambda ctx, state: Status("live"),
)
