"""Mission review uses frozen telemetry and published references, scoped to the robot."""

import httpx
from fastapi.testclient import TestClient
from test_fleet_integration import BASE, TestLink
from test_fleet_twins import gateway

from medbot import fleet_partners as partners
from medbot.fleet_events import FleetRecorder

ROBOT = "cerber"
DRILL = "/api/fleet/cerber/drill"
CONSENT = {"drill_consent": True}


async def test_debrief_compares_persisted_mission_events_with_actual_clickhouse_select(
    tmp_path,
):
    queried = []

    def clickhouse(req):
        if req.content.startswith(b"SELECT"):
            assert req.url.params["param_mission"] == "exercise-1"
            assert req.url.params["param_robot"] == ROBOT
            assert b"FINAL" in req.content and b"{mission:String}" in req.content
            queried.append(True)
            return httpx.Response(
                200, json={"data": [{"kind": "simulated_goal", "n": "2"}]}
            )
        return httpx.Response(200)

    rec = FleetRecorder(
        tmp_path / "events.sqlite",
        clickhouse_url="https://db.invalid",
        transport=httpx.MockTransport(clickhouse),
    )
    await rec.start()
    try:
        for mission in ["exercise-1", "exercise-2"]:
            assert rec.record(mission, ROBOT, "simulated_goal", x=3, y=4)
        local, archive = await rec.drill_metrics("exercise-1", ROBOT)
        assert local["counts"] == {"simulated_goal": 1}
        assert archive["counts"] == {"simulated_goal": 2} and queried == [True]
        assert archive["counts_match_local"] is False
    finally:
        await rec.stop()


def test_finish_flush_timeout_keeps_the_exercise_open(tmp_path, monkeypatch):
    app = gateway(tmp_path, TestLink())

    async def timeout(mission, robot):
        raise TimeoutError()

    monkeypatch.setattr(app.state.fleet.recorder, "drill_metrics", timeout)
    with TestClient(app, base_url=BASE) as c:
        app.state.test_medic.login(c)
        app.state.test_medic.connect(c, ROBOT)
        response = c.post(DRILL + "/finish", json=CONSENT)
        assert (
            response.status_code == 503
            and "still being written" in response.json()["detail"]
        )
        assert not app.state.fleet.drill_reports.finished(ROBOT)
        assert c.get(DRILL + "/reports").json()["finished"] is False


def test_finish_freezes_latest_public_research_with_source_dates_and_robot_scope(
    tmp_path, monkeypatch
):
    retrieved = "2026-11-28T19:00:00+00:00"
    url = "https://venue.example/calendar"
    public_pin = {"latitude": 52.5241, "longitude": 13.3743}
    revisions = iter(
        ["Earlier search", "Evening exercise", "Different listing after finish"]
    )

    async def lookup(venue, *, public_pin):
        listing = next(revisions)
        return {
            "venue": venue,
            "calendar_date": "2026-11-28",
            "retrieved_at": retrieved,
            "unavailable_categories": ["notices"],
            "schedule": {
                "date": "2026-11-28",
                "status": "matched",
                "scope": "Adjacent venue's published calendar",
                "url": url,
                "excerpts": ["28.11.2026 " + listing],
            },
            "sources": [
                {
                    "id": "S1",
                    "url": url,
                    "title": "Organizer schedule",
                    "category": "schedule",
                    "snippet": listing,
                    "published_at": "2026-10-15",
                },
                {
                    "id": "S2",
                    "url": "https://venue.example/map.pdf",
                    "title": "Venue map",
                    "category": "maps",
                    "snippet": "Public visitor plan " + "floor " * 120,
                },
                {
                    "id": "S3",
                    "url": "javascript:alert(0)",
                    "title": "Invalid source",
                    "snippet": "omitted",
                },
            ],
        }

    seen = []

    async def debrief(evidence):
        seen.append(evidence)
        return {
            "model": partners.GEMINI_MODEL,
            "summary": "Saved exercise evidence [T1].",
            "unknowns": [],
            "source_ids": ["T1"],
            "improvements": ["Check additional waypoints [T1]."],
        }

    monkeypatch.setattr(partners, "search_venue", lookup)
    monkeypatch.setattr(partners, "mission_review", debrief)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as c:
        app.state.test_medic.login(c)
        app.state.test_medic.connect(c, ROBOT)
        for _ in range(2):
            assert c.post("/api/fleet/cerber/research", json=public_pin).is_success
        # Live screens have no saved lookup to reload. Only the retrospective reads the archive.
        assert c.get("/api/fleet/cerber/overview").json()["research"] is None
        frozen = c.post(DRILL + "/finish", json=CONSENT).json()
        evidence = seen[0]
        assert evidence["R0"]["berlin_calendar_date"] == "2026-11-28"
        assert evidence["R0"]["retrieved_at"] == retrieved
        assert evidence["R0"]["unavailable_categories"] == ["notices"]
        checked = evidence["R0"]["schedule_check"]
        assert checked["status"] == "matched" and checked["venue_scope"].startswith(
            "Adjacent venue"
        )
        assert checked["quoted_rows"] == ["28.11.2026 Evening exercise"]
        assert (
            evidence["R1"]["quoted_excerpt"] == "Evening exercise"
            and evidence["R1"]["dated_schedule_entry"]
        )
        assert (
            evidence["R1"]["page_publication_date"] == "2026-10-15"
            and evidence["R1"]["url"] == url
        )
        assert (
            len(evidence["R2"]["quoted_excerpt"]) == 500
            and not evidence["R2"]["dated_schedule_entry"]
        )
        assert "R3" not in evidence
        assert c.post("/api/fleet/cerber/research", json=public_pin).is_success
        assert c.post(DRILL + "/finish", json=CONSENT).json()["evidence"] == evidence
        app.state.test_medic.connect(c, "cerber-02")
        assert c.post("/api/fleet/cerber-02/drill/finish", json=CONSENT).is_success
        assert seen[1]["R0"]["status"] == "no_saved_lookup" and "R1" not in seen[1]
    with TestClient(gateway(tmp_path, TestLink()), base_url=BASE) as c:
        c.app.state.test_medic.login(c)
        assert c.get(DRILL + "/reports").status_code == 403
        c.app.state.test_medic.connect(c, ROBOT)
        archived = c.get(
            DRILL + "/reports", params={"mission_id": frozen["mission_id"]}
        ).json()
        assert (
            archived["after_action"]["evidence"]["R1"]["quoted_excerpt"]
            == "Evening exercise"
        )


async def test_objective_assessment_requires_mission_evidence_and_an_explicit_objective(
    monkeypatch,
):
    import json

    import pytest

    status = {"status": "met", "assessment": "The operator observed the handoff [N1]."}

    async def answer(payload, *, selected=None):
        submitted = json.loads(payload["contents"][0]["parts"][0]["text"])
        assert "mission_evidence" in submitted
        rubric = payload["systemInstruction"]["parts"][0]["text"]
        assert "score the simulated milestones" in rubric
        assert "inline citation to the record supporting that specific claim" in rubric
        assert "Use unknown if the objective is absent" in rubric
        return selected or partners.GEMINI_MODEL, json.dumps(
            {
                "summary": "A handoff was recorded [N1].",
                "unknowns": [],
                "source_ids": ["N1", "R1", "T2"],
                "improvements": ["Record the receiving team in the next handoff [N1]."],
                "outcome": status,
            }
        )

    monkeypatch.setattr(partners, "_gemini_json", answer)
    evidence = {
        "N0": {"objective": "Document a human-to-human handoff."},
        "N1": {
            "conversation_outcome": "Medic reported handing over to the receiving team."
        },
        "R1": {"quoted_excerpt": "An organizer scheduled a public event."},
        "T2": {
            "events": [
                {"kind": "handoff_reviewed", "captured_at": "2026-11-29T01:30:00Z"}
            ]
        },
    }
    report = await partners.mission_review(evidence)
    assert report["outcome"]["status"] == "met"
    status["assessment"] = "The handoff approval was recorded at 01:30 UTC [T2]."
    assert (await partners.mission_review(evidence))["outcome"]["status"] == "met"
    no_goal = await partners.mission_review({**evidence, "N0": {"objective": None}})
    assert no_goal["outcome"]["status"] == "unknown" and "N0" in no_goal["source_ids"]
    status["assessment"] = "The organizer scheduled the event [R1]."
    with pytest.raises(partners.PartnerError):
        await partners.mission_review(evidence)
