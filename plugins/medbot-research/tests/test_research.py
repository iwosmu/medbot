"""Exercise the Hub plugin and shared search code with a local Tavily transport stub."""

import os

import pytest
from pydantic import ValidationError

from medbot import fleet_partners
from medbot.hub.api import Unavailable
from medbot.hub.registry import check_manifest
from medbot.hub.testing import context, run_tool
from medbot_research import VenueQuery, plugin

QUERY = {"venue": "City Hall", "locality": "Testtown", "date": "2030-02-14"}
KEY = {"TAVILY_API_KEY": "scoped-unit-test-value"}


def test_manifest_and_missing_secret(monkeypatch):
    assert check_manifest(plugin, builtin=False) is None
    ctx, _ = context(plugin)
    assert plugin.check(ctx, None).state == "unavailable"
    monkeypatch.setenv("TAVILY_API_KEY", "outside-plugin-scope")
    with pytest.raises(Unavailable, match="TAVILY_API_KEY"):
        run_tool(plugin, "research.venue", QUERY)


def test_live_requests_use_the_requested_date_topics_and_scoped_key_even_when_repeated(monkeypatch):
    sent = []
    monkeypatch.setenv("TAVILY_API_KEY", "unrelated-environment-key")
    monkeypatch.delenv("TAVILY_ALLOWED_DOMAINS", raising=False)

    async def search(service, url, headers, payload):
        assert service == "Tavily" and url == "https://api.tavily.com/search"
        assert headers["Authorization"] == "Bearer scoped-unit-test-value"
        assert os.environ["TAVILY_API_KEY"] == "unrelated-environment-key"
        text = payload["query"]
        sent.append(text)
        assert QUERY["date"] in text and QUERY["venue"] in text and QUERY["locality"] in text
        assert "notices" not in text and "time_range" not in payload
        subject = "Visitor floor plan" if "floor plan" in text else "Event calendar"
        return {"results": [
            {"title": subject, "content": f"Public {subject} for {QUERY['venue']}.",
             "url": "https://town.example/" + ("map" if "plan" in subject else "calendar"),
             "published_date": "2030-02-10"},
            {"title": subject, "content": "Private address", "url": "http://localhost/test"},
        ]}

    monkeypatch.setattr(fleet_partners, "_post_json", search)
    for _ in range(2):
        brief, events = run_tool(plugin, "research.venue", {**QUERY, "topics": ["layout", "program"]}, secrets=KEY)
        assert brief.source == "live" and {c.topic for c in brief.claims} == {"layout", "program"}
        assert all(c.url.startswith("https://town.example/") and c.passage.startswith("Public") for c in brief.claims)
        assert all(c.retrieved_at == brief.retrieved_at and c.published_at == "2030-02-10" for c in brief.claims)
        assert brief.unknowns and "dated organizer" in brief.unknowns[0]
        assert events == [("research.brief_made", {"venue": "City Hall", "claims": 2, "unknowns": 1, "source": "live"})]
    assert len(sent) == 4


def test_topics_and_setting_bound_claims(monkeypatch):
    async def lookup(*args, **kwargs):
        assert kwargs["topics"] == ["access"]
        return {"retrieved_at": "2026-11-29T12:00:00Z", "sources": [
            {"url": "https://hall.example/visit", "title": "Visitor entrance", "snippet": "Step-free access.", "category": "maps"},
            {"url": "https://hall.example/map", "title": "Campus map", "snippet": "Campus floor plan.", "category": "maps"},
            {"url": "https://hall.example/arrival", "title": "Arrivals", "snippet": "Accessible bus stop.", "category": "maps"},
        ]}

    monkeypatch.setattr(fleet_partners, "search_venue", lookup)
    brief, _ = run_tool(plugin, "research.venue", {**QUERY, "topics": ["access"]}, secrets=KEY, settings={"max_results": 1})
    assert [(c.topic, c.text) for c in brief.claims] == [("access", "Visitor entrance")]
    assert brief.unknowns == []


def test_provider_failure_gives_a_safe_error(monkeypatch):
    async def fail(*args, **kwargs):
        raise fleet_partners.PartnerError(502, "private diagnostic")

    monkeypatch.setattr(fleet_partners, "search_venue", fail)
    with pytest.raises(Unavailable, match="live venue search") as err:
        run_tool(plugin, "research.venue", QUERY, secrets=KEY)
    assert "private diagnostic" not in str(err.value)


@pytest.mark.parametrize("changes", [
    {"venue": "52.51630, 13.37770"}, {"locality": "52.5, 13.3"}, {"topics": []},
    {"venue": "Person@example.com"}, {"date": "2026-02-30"}, {"patient": "private"},
])
def test_only_public_query_fields_are_accepted(changes):
    with pytest.raises(ValidationError):
        VenueQuery(**{**QUERY, **changes})
