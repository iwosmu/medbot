"""Live, cited public venue research through the Hub's scoped Tavily credential."""

from __future__ import annotations

import asyncio
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from medbot import fleet_partners
from medbot.hub.api import Call, Plugin, Setting, Status, Tool, Unavailable

Topic = Literal["program", "access", "layout", "notices"]
COORDINATES = re.compile(r"-?\d{1,3}\.\d{4,}|^\s*[-+]?\d+(?:\.\d+)?\s*[,;]\s*[-+]?\d+(?:\.\d+)?\s*$")
MAP_TERMS = {
    "access": re.compile(r"\baccess\b|accessib|step.free|wheelchair|entrance|arrival|barrierefrei|zugang|eing[aä]ng|anfahrt|public transport", re.I),
    "layout": re.compile(r"\bmaps?\b|plan\b|floor.?plan|visitor map|layout|room|etage|stockwerk", re.I),
}


class VenueQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    venue: str = Field(min_length=2, max_length=120, description="Public venue name")
    locality: str = Field(min_length=2, max_length=120, description="Town or district")
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="Calendar date, YYYY-MM-DD")
    topics: list[Topic] = Field(min_length=1, max_length=4, default_factory=lambda: ["program", "access", "layout", "notices"])

    @field_validator("venue", "locality")
    @classmethod
    def _public_name(cls, value: str) -> str:
        if COORDINATES.search(value):
            raise ValueError("no coordinates: name the public venue and locality")
        if any(c in value for c in ("@", "\n", "\r", "://")) or re.search(r"\+?\d[\d ()-]{6,}\d", value):
            raise ValueError("Supply only a public venue and locality")
        name = " ".join(value.split())
        if len(name) < 2:
            raise ValueError("Supply a venue and locality")
        return name

    @field_validator("date")
    @classmethod
    def _calendar_date(cls, value: str) -> str:
        date.fromisoformat(value)
        return value


class Claim(BaseModel):
    text: str
    topic: Topic
    url: str
    passage: str
    published_at: str | None
    retrieved_at: str
    status: Literal["reported", "conflicting", "unknown"]


class Brief(BaseModel):
    source: Literal["live"]
    venue: str
    locality: str
    date: str
    claims: list[Claim]
    unknowns: list[str]
    retrieved_at: str
    note: str


def check(ctx, _state) -> Status:
    if not (ctx.secret("TAVILY_API_KEY") or "").strip():
        return Status("unavailable", "Set the research plugin's TAVILY_API_KEY.")
    return Status("live")


def venue(call: Call, q: VenueQuery) -> Brief:
    key = (call.ctx.secret("TAVILY_API_KEY") or "").strip()
    if not key:
        raise Unavailable("Set the research plugin's TAVILY_API_KEY.")
    limit = call.settings["max_results"]
    if type(limit) is not int or limit <= 0:
        raise ValueError("The research max_results setting must be a positive integer.")

    async def search():
        async with asyncio.timeout(85):
            return await fleet_partners.search_venue(
                q.venue, q.locality, on_date=date.fromisoformat(q.date),
                topics=q.topics, api_key=key,
            )

    try:
        # Hub tools are synchronous, including direct Python calls from an active event loop.
        with ThreadPoolExecutor(max_workers=1) as worker:
            lookup = worker.submit(asyncio.run, search()).result()
    except (fleet_partners.PartnerError, TimeoutError):
        raise Unavailable("The live venue search is unavailable. Retry the request.") from None

    claims = []
    found = set()
    for row in lookup["sources"]:
        category = row["category"]
        if category in ("schedule", "calendar"):
            matching = ["program"]
        elif category == "notices":
            matching = ["notices"]
        else:
            content = row["title"] + " " + row["snippet"]
            matching = [topic for topic, terms in MAP_TERMS.items() if terms.search(content)]
        for topic in matching:
            if topic not in q.topics:
                continue
            found.add(topic)
            if len(claims) < limit:
                claims.append(Claim(
                    topic=topic, text=row["title"], passage=row["snippet"], url=row["url"],
                    published_at=row.get("published_at"), retrieved_at=lookup["retrieved_at"], status="reported",
                ))
    missing = set(lookup.get("unavailable_categories", []))
    categories = {"program": "calendar", "access": "maps", "layout": "maps", "notices": "notices"}
    unknowns = []
    for topic in dict.fromkeys(q.topics):
        if categories[topic] in missing:
            unknowns.append(f"The public {topic} search was unavailable.")
        elif topic not in found:
            unknowns.append(f"No public source found for {topic}.")
    if "program" in q.topics and (lookup.get("schedule") or {}).get("status") != "matched":
        unknowns.append(f"A specific event on {q.date} could not be confirmed from a dated organizer entry.")
    brief = Brief(source="live", venue=q.venue, locality=q.locality, date=q.date, claims=claims,
                  unknowns=unknowns, retrieved_at=lookup["retrieved_at"],
                  note="Public sources cover venue plans and visitor information. Confirm conditions on scene.")
    call.emit("research.brief_made", {"venue": q.venue, "claims": len(claims), "unknowns": len(unknowns), "source": "live"})
    return brief


plugin = Plugin(
    name="research",
    version="0.2.0",
    summary="Fresh Tavily research on a public venue, with source passages and retrieval times",
    issue=20,
    owner="Kimoworwa",
    scopes={"research:query": "run a venue search and read its cited brief"},
    events=["research.brief_made"],
    settings={"max_results": Setting(int, 5, "maximum claims in one brief")},
    secrets=["TAVILY_API_KEY"],
    tools=[Tool("research.venue", venue, scope="research:query",
                summary="Look up a public venue's program, access, layout or notices for a date", blocking=True)],
    check=check,
)
