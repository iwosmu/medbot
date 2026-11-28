import math

import httpx
import pytest

from medbot import fleet_geography as geo
from medbot.fleet_calendar import CALENDARS
from medbot.fleet_sites import SITES


@pytest.mark.parametrize(
    "robot, venue",
    [
        ("cerber", "The Delta Campus"),
        ("cerber-02", "Futurium"),
        ("cerber-03", "Tempelhofer Feld"),
    ],
)
async def test_registered_pins_resolve_independently_and_have_official_event_sources(
    robot, venue, monkeypatch
):
    async def unexpected(*coords):
        pytest.fail(
            "published pin must not disclose this GPS fix to a geocoding service"
        )

    monkeypatch.setattr(geo, "_nearby", unexpected)
    site = SITES[robot]
    result = await geo.resolve_place(site.latitude + 0.0001, site.longitude)
    assert (result["venue"], result["city"], result["country"]) == (
        venue,
        "Berlin",
        "Germany",
    )
    assert result["distance_m"] == 11 and result["method"] == "public_venue_pin"
    assert result["source_url"] == site.public()["coordinate_source"]
    assert result["visitor_url"] == site.public()["visitor_url"] and venue in CALENDARS


@pytest.mark.parametrize(
    "lat, lon",
    [
        (True, 10),
        (None, 10),
        (1, "0"),
        (0, 181),
        (-91, 0),
        (math.nan, 0),
        (0, math.inf),
    ],
)
async def test_rejects_invalid_coordinates(lat, lon):
    with pytest.raises(ValueError):
        await geo.resolve_place(lat, lon)


async def test_unknown_fix_queries_only_coarse_coordinates_and_labels_the_evidence(
    monkeypatch,
):
    async def nearby(lat, lon):
        assert (lat, lon) == (37.789, -122.403)
        return [
            {
                "title": "Public museum",
                "pageid": 12,
                "lat": 37.78931,
                "lon": -122.40327,
                "dist": 0,
            },
            {"title": "Elsewhere", "pageid": 13, "lat": 20, "lon": 10, "dist": 0},
            {"title": "Invalid", "pageid": 14, "lat": True, "lon": -122.4},
        ]

    monkeypatch.setattr(geo, "_nearby", nearby)
    result = await geo.resolve_place(37.78921, -122.40327)
    assert (result["venue"], result["method"], result["distance_m"]) == (
        "Public museum",
        "nearby_landmark",
        11,
    )
    assert result["source_url"] == "https://en.wikipedia.org/?curid=12"
    assert (
        result["city"] is None
        and result["country"] is None
        and len(result["candidates"]) == 1
    )


async def test_ambiguous_and_empty_results_leave_the_venue_unassigned(monkeypatch):
    rows = [
        {"title": title, "pageid": idx + 1, "lat": 40.0, "lon": 10.0001 + idx / 10_000}
        for idx, title in enumerate(("Square", "Museum"))
    ]

    async def nearby(*_):
        return rows

    monkeypatch.setattr(geo, "_nearby", nearby)
    assert (await geo.resolve_place(40, 10))["method"] == "ambiguous"
    rows.clear()
    result = await geo.resolve_place(40, 10)
    assert result["venue"] is None and result["method"] == "unresolved"


async def test_network_outage_is_distinct_from_no_nearby_places(monkeypatch):
    async def unavailable(*_):
        raise httpx.ConnectError("unreachable")

    monkeypatch.setattr(geo, "_nearby", unavailable)
    result = await geo.resolve_place(-40, 170)
    assert result["method"] == "lookup_unavailable" and result["source_url"] is None


def test_saved_summary_keeps_every_original_citation_including_later_calendar_sources():
    from medbot.fleet_partners import public_research_summary, venue_review_evidence

    rows = [
        {
            "id": f"S{i}",
            "category": "maps",
            "title": f"Visitor guide {i}",
            "url": f"https://example.org/page/{i}",
            "snippet": "Visitor desk at the public entrance.",
        }
        for i in range(1, 7)
    ]
    rows[-1].update(category="schedule", title="Public festival calendar")
    lookup = {
        "sources": rows,
        "schedule": {
            "status": "matched",
            "excerpts": ["Public demo, 12:00"],
            "source_id": "S6",
            "url": rows[-1]["url"],
            "scope": "Public venue",
        },
    }
    lookup["summary"] = public_research_summary(lookup)
    evidence = venue_review_evidence(lookup)
    assert len(evidence) == 6
    saved = evidence.pop("R0")["summary"]
    assert saved == lookup["summary"] and saved["source_ids"] == ["S6", "S1"]
    urls = {row["lookup_source_id"]: row["url"] for row in evidence.values()}
    assert [urls[ref] for ref in saved["source_ids"]] == [
        rows[-1]["url"],
        rows[0]["url"],
    ]

    rows[-1]["url"] = "https://127.0.0.1/private"
    assert "summary" not in venue_review_evidence(lookup)["R0"]
