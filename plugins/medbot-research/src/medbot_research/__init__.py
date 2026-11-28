"""research: venue research with citations (Kimoworwa's design, issue #20), as a medbot hub plugin.

The provider today is a fixture: a made-up venue with a dated event and a
named room. Every answer says "source": "fixture". The Tavily client goes in
TavilyProvider; it is not built, and nothing here was checked against Tavily.

What never goes to a search: patient details, and exact live coordinates.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from medbot.hub.api import Call, Plugin, Setting, Status, Tool

FIXTURE = Path(__file__).with_name("fixture_venue.json")
COORDINATES = re.compile(r"-?\d{1,3}\.\d{4,}")  # 52.5163 or 13.3777: a live position, which no search may get
Topic = Literal["program", "access", "layout", "notices"]


class VenueQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: str = Field(min_length=2, max_length=120, description="a public venue's name, confirmed on the scene")
    locality: str = Field(min_length=2, max_length=120, description="the town or district")
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD")
    topics: list[Topic] = Field(default_factory=lambda: ["program", "access", "layout", "notices"])

    @field_validator("venue", "locality")
    @classmethod
    def _no_position(cls, v: str) -> str:
        if COORDINATES.search(v):
            raise ValueError("no coordinates: name the public venue, not the robot's position")
        return " ".join(v.split())


class Claim(BaseModel):
    text: str
    topic: Topic
    url: str
    passage: str  # the words of the source the claim rests on
    published_at: str | None
    retrieved_at: str
    status: Literal["reported", "conflicting", "unknown"]


class Brief(BaseModel):
    source: Literal["live", "fixture"]
    venue: str
    locality: str
    date: str
    claims: list[Claim]
    unknowns: list[str]  # what no credible source said
    retrieved_at: str
    note: str  # what the brief is not


class ResearchProvider(Protocol):
    source: Literal["live", "fixture"]

    def venue(self, q: VenueQuery, max_results: int) -> Brief: ...


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


NOTE = "Public sources about a venue. They do not say where a person is or what happened: confirm on the scene."


class FixtureProvider:
    """The stand-in: one made-up venue from fixture_venue.json. Every answer says source: fixture."""

    source = "fixture"

    def __init__(self, path: Path = FIXTURE) -> None:
        self.data = json.loads(path.read_text())

    def venue(self, q: VenueQuery, max_results: int) -> Brief:
        known = self.data["venue"].casefold() == q.venue.casefold()
        claims = [Claim(**c, retrieved_at=self.data["retrieved_at"]) for c in self.data["claims"] if c["topic"] in q.topics] if known else []
        unknowns = list(self.data["unknowns"]) if known else [f"the fixture knows only '{self.data['venue']}'; nothing is known about '{q.venue}'"]
        return Brief(source="fixture", venue=q.venue, locality=q.locality, date=q.date, claims=claims[:max_results], unknowns=unknowns, retrieved_at=now(), note=NOTE)


class TavilyProvider:
    """Where the real Tavily client goes (Search, Map, Extract; docs.tavily.com). Not built."""

    source = "live"

    def __init__(self, key: str) -> None:
        self._key = key  # never logged, never in an answer or an event

    def venue(self, q: VenueQuery, max_results: int) -> Brief:
        raise NotImplementedError("the Tavily client is not built yet (issue #20)")


def start(ctx) -> ResearchProvider:
    # The fixture until TavilyProvider is built. When it is: return TavilyProvider(key) if ctx.secret("TAVILY_API_KEY").
    return FixtureProvider()


def check(ctx, provider) -> Status:
    if provider.source == "fixture":
        key = "set, but the Tavily client is not built" if ctx.secret("TAVILY_API_KEY") else "not set"
        return Status("stand_in", f"answers come from a fixture venue; TAVILY_API_KEY is {key}")
    return Status("live")


def venue(call: Call, q: VenueQuery) -> Brief:
    """A cited brief about a public venue: the scheduled event, access, layout, notices."""
    brief = call.state.venue(q, call.settings["max_results"])
    call.emit("research.brief_made", {"venue": q.venue, "claims": len(brief.claims), "unknowns": len(brief.unknowns), "source": brief.source})
    return brief


plugin = Plugin(
    name="research",
    version="0.1.0",
    summary="Venue research with citations (Tavily, #20). Today a fixture: every answer says source: fixture",
    issue=20,
    owner="Kimoworwa",
    scopes={"research:query": "run a venue search and read its cited brief"},
    events=["research.brief_made"],
    settings={"max_results": Setting(int, 5, "claims in one brief, at most")},
    secrets=["TAVILY_API_KEY"],
    tools=[Tool("research.venue", venue, scope="research:query", summary="A cited brief about a public venue: its event, access, layout and notices", blocking=True)],
    start=start,
    check=check,
)
