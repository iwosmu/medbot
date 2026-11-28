"""Nearby transit information must identify a real published stop and affect public transport there."""

import pytest

from medbot import fleet_partners as partners
from medbot.fleet_calendar import DELTA_CAMPUS
from medbot.fleet_transit import nearby_notice


@pytest.mark.parametrize(
    "venue, text, stop",
    [
        (
            DELTA_CAMPUS,
            "Am U-Bahnhof Rathaus Neukölln ist der Aufzug außer Betrieb.",
            "Rathaus Neukölln",
        ),
        (
            "Futurium",
            "The lift at Berlin Hauptbahnhof is out of service.",
            "Berlin Hauptbahnhof",
        ),
        (
            "Tempelhofer Feld",
            "Bus M43 is diverted at the stop Golßener Straße.",
            "Golßener Straße",
        ),
        (
            "Tempelhofer Feld",
            "Haltestelle Friedhöfe Columbiadamm wird verlegt.",
            "Friedhöfe Columbiadamm",
        ),
    ],
)
def test_published_stops_match_specific_disruptions(venue, text, stop):
    row = nearby_notice(
        venue,
        "https://www.bvg.de/de/verbindungen/stoerungsmeldungen",
        "Service information",
        text,
    )
    assert row == {
        "nearby_stop": stop,
        "snippet": text,
        "kind": "Nearby public transport notice",
    }


@pytest.mark.parametrize(
    "url,title,snippet",
    [
        (
            "https://other.example/notice",
            "Lift closed at Berlin Hauptbahnhof",
            "Berlin Hauptbahnhof lift out of service",
        ),
        (
            "https://bvg.de.other.example/notice",
            "Lift closed at Berlin Hauptbahnhof",
            "Unverified publisher",
        ),
        (
            "https://www.berlin.de/tickets/event",
            "Lift closed at Berlin Hauptbahnhof",
            "Calendar advertisement",
        ),
        (
            "https://www.bvg.de/notice",
            "Train service interrupted at Potsdam Hauptbahnhof",
            "Details at this station.",
        ),
        (
            "https://www.bvg.de/notice",
            "Rathaus Neukölln lift outage",
            "The next stop is unavailable.",
        ),
        (
            "https://www.bvg.de/notice",
            "Berlin Hauptbahnhof",
            "Arrive at Berlin Hauptbahnhof. The lift at Wedding is closed.",
        ),
        (
            "https://www.bvg.de/notice",
            "Berlin Hauptbahnhof",
            "Shops near Berlin Hauptbahnhof are closed.",
        ),
    ],
)
def test_other_stops_unqualified_private_publishers_and_unrelated_closures_are_not_matched(
    url, title, snippet
):
    assert nearby_notice("Futurium", url, title, snippet) is None


async def test_nearby_transit_notice_retains_publisher_and_scope_in_research_and_review(
    monkeypatch,
):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)
    searches = []
    url = "https://www.berlin.de/ba-mitte/aktuelles/fixture"

    async def provider(_service, endpoint, _headers, body):
        if endpoint.endswith("/extract"):
            return {"results": []}
        searches.append(body)
        if body.get("time_range") != "week":
            return {"results": []}
        return {
            "results": [
                {
                    "url": url,
                    "title": "Access update for rail passengers",
                    "content": "The lift at Berlin Hauptbahnhof is out of service.",
                },
                {
                    "url": "https://www.bvg.de/en/service/example",
                    "title": "Lift at Berlin Ostbahnhof is closed",
                    "content": "Use a different lift at Ostbahnhof.",
                },
                {
                    "url": "https://www.bvg.de/en/service/nearby",
                    "title": "Travel to the Futurium",
                    "content": "Lift closed at Zoo station. Berlin Hauptbahnhof also serves Futurium.",
                },
            ]
        }

    monkeypatch.setattr(partners, "_post_json", provider)
    result = await partners.search_venue("Futurium", public_pin=(52.524, 13.374))
    assert (
        len(
            [
                search
                for search in searches
                if search["include_domains"] != ["futurium.de"]
            ]
        )
        == 3
    )
    (notice_query,) = [r for r in searches if r.get("time_range")]
    assert (
        "Berlin Hauptbahnhof" in notice_query["query"]
        and "bvg.de" in notice_query["include_domains"]
    )
    (row,) = result["sources"]
    assert (
        row["url"] == url
        and row["category"] == "notices"
        and row["kind"] == "Nearby public transport notice"
    )
    assert (
        "Nearby public transport at Berlin Hauptbahnhof"
        in partners.public_research_summary(result)["text"]
    )
    saved = partners.venue_review_evidence(result)["R1"]
    assert saved["scope"] == row["kind"] and saved["nearby_stop"] == row["nearby_stop"]
