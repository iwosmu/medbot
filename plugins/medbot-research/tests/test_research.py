"""The research plugin, run with medbot's test helper: no server, no network."""

import pytest
from pydantic import ValidationError

from medbot.hub.registry import check_manifest
from medbot.hub.testing import run_tool
from medbot_research import FixtureProvider, VenueQuery, plugin


def test_the_manifest_keeps_the_rules():
    assert check_manifest(plugin, builtin=False) is None


def test_a_known_venue_gives_a_cited_brief_labelled_fixture():
    brief, events = run_tool(plugin, "research.venue", {"venue": "Fixture Hall", "locality": "Testtown", "date": "2026-11-28"})
    assert brief.source == "fixture"
    assert brief.claims and all(c.url.startswith("https://example.org/") and c.passage for c in brief.claims)
    assert any(c.status == "conflicting" for c in brief.claims)
    assert "how many people are in Hall B now" in brief.unknowns
    assert events == [("research.brief_made", {"venue": "Fixture Hall", "claims": 5, "unknowns": 2, "source": "fixture"})]


def test_an_unknown_venue_is_unknown_not_invented():
    brief, _ = run_tool(plugin, "research.venue", {"venue": "Other Place", "locality": "Testtown", "date": "2026-11-28"})
    assert brief.source == "fixture" and brief.claims == []
    assert "Other Place" in brief.unknowns[0]


def test_topics_and_max_results_limit_the_claims():
    brief, _ = run_tool(plugin, "research.venue", {"venue": "Fixture Hall", "locality": "Testtown", "date": "2026-11-28", "topics": ["layout"]}, settings={"max_results": 1})
    assert [c.topic for c in brief.claims] == ["layout"]


def test_coordinates_never_go_to_a_search():
    with pytest.raises(ValidationError, match="no coordinates"):
        VenueQuery(venue="52.51630, 13.37770", locality="x", date="2026-11-28")


def test_the_fixture_is_fictional():
    assert all("example.org" in c["url"] for c in FixtureProvider().data["claims"])
