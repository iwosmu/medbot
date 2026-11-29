"""The manual live verifier must label incomplete evidence and trace its real source IDs."""

import asyncio
import importlib.util
from pathlib import Path

import pytest

script = Path(__file__).resolve().parents[1] / "scripts/check_partner_services.py"
spec = importlib.util.spec_from_file_location("check_partner_services", script)
assert spec and spec.loader
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


@pytest.mark.parametrize(
    "cited,expected", [(["F1", "S1"], True), (["O1", "S1"], False)]
)
def test_gemini_check_requires_a_frame_and_returned_venue_evidence(
    monkeypatch, cited, expected
):
    async def fake(venue, observations, sources, *, image_jpeg):
        assert image_jpeg.startswith(b"\xff\xd8") and "synthetic" in observations[0]
        return {"model": "test", "source_ids": cited, "summary": "Exercise handoff."}

    monkeypatch.setattr(verify.partners, "logistics_brief", fake)
    assert asyncio.run(verify.check_gemini([{"id": "S1"}])) is expected


@pytest.mark.parametrize("matched", [False, True])
def test_registered_pins_use_shared_lookup_validate_summary_and_date(
    monkeypatch, capsys, matched
):
    seen = []

    async def search(venue, *, public_pin):
        seen.append((venue, public_pin))
        url = "https://example.org/calendar"
        schedule = {
            "status": "matched" if matched else "no_match",
            "excerpts": ["Opening programme"] if matched else [],
            "date": "2026-11-28",
            "scope": venue,
            "url": url,
            "verification_method": "publisher_direct_after_tavily",
        }
        if matched:
            schedule["source_id"] = "S1"
        return {
            "venue": venue,
            "city": "Berlin",
            "calendar_date": "2026-11-28",
            "retrieved_at": "2026-11-28T09:00:00Z",
            "schedule": schedule,
            "unavailable_categories": [],
            "sources": [
                {
                    "id": "S1",
                    "title": "Venue calendar",
                    "url": url,
                    "category": "schedule" if matched else "maps",
                    "snippet": "Published opening programme and public information.",
                }
            ],
        }

    monkeypatch.setattr(verify.partners, "search_venue", search)
    for place in verify.PUBLIC_PLACES:
        lookup, ok = asyncio.run(verify.check_tavily(place.latitude, place.longitude))
        assert lookup["venue"] == place.venue
        assert ok == (matched or place.venue != verify.DELTA_CAMPUS)
    assert seen == [
        (place.venue, (round(place.latitude, 3), round(place.longitude, 3)))
        for place in verify.PUBLIC_PLACES
    ]
    output = capsys.readouterr().out
    assert "S1 → R1" in output
    assert ("Schedule date verified" in output) is matched
    assert ("no dated listing was verified" in output) is not matched


def test_fabricated_summary_id_or_missing_review_source_fails():
    result = {"sources": [{"id": "S1", "url": "https://example.org/"}]}
    summary = {"text": "Meeting point [S2]", "source_ids": ["S2"]}
    assert not verify.checks_summary(result, summary, {"R1": result["sources"][0]})
    summary = {"text": "Public visitor guide [S1]", "source_ids": ["S1"]}
    assert not verify.checks_summary(result, summary, {"R0": {}})


@pytest.mark.parametrize("reference,expected", [("N1", True), ("T1", False)])
def test_operational_objective_requires_evidence_of_actual_operator_report(
    monkeypatch, reference, expected
):
    async def review(evidence):
        assert (
            evidence["N0"]["objective"]
            and evidence["N1"]["operator_reported_conversation_outcome"]
        )
        return {
            "model": verify.partners.GEMINI_FALLBACK,
            "outcome": {"status": "met", "assessment": f"Confirmed [{reference}]."},
            "source_ids": [reference],
        }

    monkeypatch.setattr(verify.partners, "mission_review", review)
    assert asyncio.run(verify.check_review(None)) is expected


def test_logs_strip_credentials_and_tracking_query(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "private-diagnostic-example")
    assert (
        verify.public_text("sample private-diagnostic-example") == "sample [redacted]"
    )
    assert (
        verify.public_url("https://example.org/page?key=private-diagnostic-example")
        == "https://example.org/page"
    )
    assert not verify.public_url("https://user:password@example.org/page")
