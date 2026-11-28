"""The mission record: read events in the envelope, append a note or an observation.

Today the provider is the panel's JSONL log (incidents.Store); a ClickHouse
uploader (#18) will copy it. A caller may append only the open families
note.* and observation.*: everything else is written by its owner.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..api import Call, Plugin, Resource, Status, Tool
from ..envelope import Envelope

OPEN = r"^(note|observation)\.[a-z][a-z0-9_]{0,40}$"
TIME = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$"


class EventsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after: int = Field(0, ge=0, description="events with a seq above this")
    limit: int = Field(100, ge=1, le=500)
    kind_prefix: str | None = Field(None, max_length=80, pattern=r"^[a-z][a-z0-9_.]*$", description="e.g. 'note.' or 'incident.'")


class Events(BaseModel):
    events: list[Envelope]
    last: int  # the last seq of the whole log


class NewEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(pattern=OPEN, description="note.<verb> or observation.<verb>, e.g. note.added")
    data: dict[str, Any] = Field(default_factory=dict, description="at most 8 kB of JSON; no secrets, photos, audio or patient notes")
    correlation_id: str | None = Field(None, max_length=80)
    observed_at: str | None = Field(None, pattern=TIME, description="when it happened, UTC, e.g. 2026-11-28T15:02:11.204Z")


def events(call: Call, q: EventsQuery) -> Events:
    """Mission events after a seq, oldest first, in the envelope."""
    found, last = call.ctx.services["hub"].events(q.after, q.limit, q.kind_prefix)
    return Events(events=found, last=last)


def recent(call: Call) -> Events:
    hub = call.ctx.services["hub"]
    _, last = hub.events(0, 1)
    found, last = hub.events(max(0, last - 50), 50)
    return Events(events=found, last=last)


def append(call: Call, e: NewEvent) -> Envelope:
    """Append a note.* or observation.* event to the mission record, as the caller."""
    return call.ctx.services["hub"].emit(e.kind, e.data, call.principal, call.face, call.session, correlation_id=e.correlation_id, observed_at=e.observed_at)


def check(ctx, state) -> Status:
    if ctx.services.get("store") is None:  # the CLI: the running medbot holds the log, in its folder for the map
        return Status("unavailable", "the mission log is opened by the running medbot")
    return Status("live")


plugin = Plugin(
    name="record",
    version="0.1.0",
    summary="The mission record: every event in one envelope, local first (JSONL); ClickHouse later (#18)",
    issue=18,
    owner="Kimoworwa",
    scopes={"record:read": "read the mission's events", "record:append": "append a note.* or observation.* event"},
    events=["note.*", "observation.*"],
    tools=[
        Tool("record.events", events, scope="record:read", summary="Mission events after a seq, oldest first, in the envelope"),
        Tool("record.append", append, scope="record:append", summary="Append a note.* or observation.* event to the mission record"),
    ],
    resources=[Resource("recent", recent, scope="record:read", summary="The last 50 mission events")],
    planned=["record.upload (ClickHouse, #18)"],
    check=check,
)
