"""Exercise the actual staged dialogue, recording, human decision and durable Gemini review."""

import base64
import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_fleet_integration import BASE, TestLink
from test_fleet_twins import gateway, save_site
from test_twin_proof import house

from medbot import fleet_partners as partners
from medbot.fleet_events import FleetRecorder

ROBOT = "cerber"
DRILL = "/api/fleet/cerber/drill"
CONSENT = {"drill_consent": True}


def staged_frames():
    jpeg = (Path(__file__).parent / "fixtures/cerber-gate-a-drill.jpg").read_bytes()
    return [{"at_ms": at, "jpeg": base64.b64encode(jpeg).decode()} for at in (0, 800)]


def test_capture_check_in_and_frozen_review_survive_restart(tmp_path, monkeypatch):
    save_site(tmp_path, "reference", house())
    google = []
    fail_first = ["encounter", "debrief"]

    async def fake_post(service, url, headers, payload):
        parts = payload["contents"][0]["parts"]
        data = json.loads(parts[-1]["text"])["fictional_drill_evidence"]
        media = [p["inlineData"] for p in parts if "inlineData" in p]
        step = "encounter" if media else "debrief"
        google.append((step, data))
        if step in fail_first:
            fail_first.remove(step)
            raise partners.PartnerError(503, "Test provider unavailable.")
        if media:
            assert [entry["mimeType"] for entry in media] == [
                "image/jpeg",
                "image/jpeg",
                "video/webm",
            ]
            assert "selected still" in data["F2"] and data["D1"]["topic"] == "check_in"
            report = {
                "summary": "The actor answered the check-in [D1]. A floor sample was recorded [F2].",
                "priority": "review_now",
                "source_ids": ["D1", "F2"],
            }
        else:
            assert data["T1"]["counts"]["drill_crew_requested"] == 1
            assert data["H1"]["staged_dialogue"][0]["topic"] == "check_in"
            assert data["H1"]["camera_samples"] == 2 and data["H1"]["video_recorded"]
            assert data["C1"]["status"] == "not configured"
            report = {
                "summary": "The medic requested a crew during the simulation [H1].",
                "improvements": [
                    "Record an additional handoff question in the next exercise [H1]."
                ],
                "source_ids": ["H1"],
            }
        report["unknowns"] = []
        return {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": json.dumps(report)}]},
                }
            ]
        }

    monkeypatch.setenv("GEMINI_API_KEY", "local-test")
    monkeypatch.setattr(partners, "_post_json", fake_post)
    app = gateway(tmp_path, TestLink())
    cam = b"\x1a\x45\xdf\xa3\x42\x82\x84webm-test"
    with TestClient(app, base_url=BASE) as c:
        acc = app.state.test_medic
        assert c.get(DRILL + "/reports").status_code == 401
        acc.login(c)
        assert c.post(DRILL + "/finish", json=CONSENT).status_code == 403
        acc.connect(c, ROBOT)
        people = c.get("/api/fleet/cerber/encounters").json()["people"]
        actor = next(p["id"] for p in people if p["nearby"])
        base = DRILL + "/encounters/" + actor
        cap = dict(
            CONSENT,
            frames=staged_frames(),
            still_index=1,
            video_webm=base64.b64encode(cam).decode(),
        )
        assert c.post(base + "/report", json=cap).status_code == 409
        assert c.post(
            "/api/fleet/cerber/encounters/" + actor + "/ask", json={"topic": "check_in"}
        ).is_success
        assert (
            c.post(base + "/report", json=cap | {"drill_consent": False}).status_code
            == 400
        )
        assert (
            c.post(base + "/report", json=cap | {"still_index": 3}).status_code == 422
        )
        assert (
            c.post(base + "/report", json=cap | {"video_webm": "!" * 24}).status_code
            == 422
        )
        assert c.post(base + "/report", json=cap).status_code == 503
        listing = c.get(DRILL + "/reports").json()
        mission = listing["mission_id"]
        pending = listing["encounters"][actor]
        assert pending["status"] == "pending"
        video = pending["media"]["video_url"]
        assert c.get(video).content == cam
        assert c.get(pending["media"]["still_url"]).content == base64.b64decode(
            cap["frames"][1]["jpeg"]
        )
        result = c.post(base + "/report", json=CONSENT).json()
        assert result["priority"] == "review_now" and result["decision"] is None
        assert c.post(base + "/report", json=cap).json() == result and len(google) == 2
        decision = {"decision": "request_drill_crew"}
        reviewed = c.post(base + "/decision", json=decision).json()
        assert reviewed["decision"] == decision["decision"]
        assert c.post(base + "/decision", json=decision).json() == reviewed
        assert c.post(DRILL + "/finish", json=CONSENT).status_code == 503
        assert c.get(DRILL + "/reports").json()["finished"]
        assert c.post(base + "/report", json=cap).status_code == 409
        assert (
            c.post(
                "/api/fleet/cerber/encounters/" + actor + "/ask", json={"topic": "help"}
            ).status_code
            == 409
        )
        assert c.post("/api/auth/robots/cerber/disconnect").is_success
        assert c.get(video).status_code == 403
    with TestClient(gateway(tmp_path, TestLink()), base_url=BASE) as c:
        acc = c.app.state.test_medic
        acc.login(c)
        history = c.get(DRILL + "/reports").json()["previous"]
        assert (
            history[0]["mission_id"] == mission and history[0]["after_action"] is None
        )
        acc.connect(c, ROBOT)
        completed = c.post(
            DRILL + "/finish", json=CONSENT | {"mission_id": mission}
        ).json()
        assert completed["model"] == partners.GEMINI_MODEL
        assert (
            c.post(DRILL + "/finish", json=CONSENT | {"mission_id": mission}).json()
            == completed
        )
        assert len(google) == 4
        assert (
            c.get(DRILL + "/reports", params={"mission_id": mission}).json()[
                "after_action"
            ]
            == completed
        )
        assert (
            c.get(
                "/api/fleet/cerber-02/drill/reports", params={"mission_id": mission}
            ).status_code
            == 404
        )
        assert c.get(video).content == cam

        async def compare_trial(service, url, headers, payload):
            evidence = json.loads(payload["contents"][0]["parts"][-1]["text"])[
                "fictional_drill_evidence"
            ]
            assert (
                "H1" not in evidence
                and evidence["P1"]["counts"]["drill_crew_requested"] == 1
            )
            report = {
                "summary": "This trial ended without a check-in [T1].",
                "source_ids": ["T1", "P1"],
                "unknowns": [],
                "improvements": [
                    "Rehearse a complete interview as in the prior exercise [P1]."
                ],
            }
            return {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": json.dumps(report)}]},
                    }
                ]
            }

        monkeypatch.setattr(partners, "_post_json", compare_trial)
        assert c.post(DRILL + "/finish", json=CONSENT).is_success
    with sqlite3.connect(tmp_path / "events.sqlite") as db:
        assert (
            db.execute("SELECT COUNT(*) FROM drill_encounter_reports").fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM events WHERE json_extract(body, '$.kind') = 'drill_crew_requested'"
            ).fetchone()[0]
            == 1
        )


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
    finally:
        await rec.stop()


@pytest.mark.parametrize(
    "summary",
    [
        "A patient is visible [F2].",
        "The actor spoke [D1] and a figure is visible [F9].",
    ],
)
async def test_rejects_encounter_output_with_missing_or_invented_evidence(
    monkeypatch, summary
):
    async def fake(payload):
        return json.dumps(
            {
                "summary": summary,
                "unknowns": [],
                "source_ids": ["D1", "F2"],
                "priority": "review_now",
            }
        )

    monkeypatch.setattr(partners, "_gemini_json", fake)
    with pytest.raises(partners.PartnerError, match="uncited"):
        await partners.simulation_report(
            {"D1": "answer", "F2": "frame"}, media=[("F2", "image/jpeg", "bytes")]
        )


def test_recording_requires_current_visible_contact_but_stored_retry_travels_with_robot(
    tmp_path, monkeypatch
):
    import numpy as np
    from test_twin_api import until
    from test_twin_proof import a_map

    from medbot import fleet_encounters as scenes

    grid = np.ones((140, 200), dtype=np.uint8)
    grid[15:, 100] = 2  # a wall at x=1 with a gap at the north end
    save_site(tmp_path, "reference", a_map(grid, origin=(-4, -3)))
    actor = scenes.Actor(
        "actor-1", "Alex", "#123456", 0.1, 0.25, 0, (-1, 0.25), scenes.SCRIPTS[0]
    )
    monkeypatch.setattr(scenes, "make_actors", lambda twin, mission: [actor])
    seen = []

    async def report(evidence, *, media):
        seen.append(evidence)
        if len(seen) == 1:
            raise partners.PartnerError(503, "Offline")
        return {
            "summary": "Staged consultation complete.",
            "priority": "routine_review",
            "unknowns": [],
            "source_ids": ["D1", "F1"],
            "model": partners.GEMINI_MODEL,
        }

    monkeypatch.setattr(partners, "simulation_report", report)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as c:
        app.state.test_medic.login(c)
        app.state.test_medic.connect(c, ROBOT)
        roster = "/api/fleet/cerber/encounters"
        url = DRILL + "/encounters/actor-1/report"
        assert c.post(roster + "/actor-1/ask", json={"topic": "check_in"}).is_success
        new = dict(CONSENT, frames=staged_frames())
        assert (
            c.post(url, json=new).status_code == 503
        )  # contact verified; pending capture stored
        with c.websocket_connect("ws://127.0.0.1:8000/ws/fleet/cerber/twin") as ws:
            until(ws, "state")
            for x, within_range in [(1.8, True), (4.0, False)]:
                ws.send_json({"t": "teleport", "x": x, "y": 0.25})
                ws.send_json({"t": "not_a_command"})
                until(ws, "rejected")
                current = c.get(roster).json()["people"][0]
                assert (current["distance_m"] <= scenes.RANGE_M) is within_range
                assert not current["nearby"]
                assert c.post(url, json=new).status_code == 409 and len(seen) == 1
            retry = c.post(url, json=CONSENT)
            assert (
                retry.is_success
                and retry.json()["status"] == "ready"
                and len(seen) == 2
            )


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
    monkeypatch.setattr(partners, "simulation_report", debrief)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as c:
        app.state.test_medic.login(c)
        app.state.test_medic.connect(c, ROBOT)
        for _ in range(2):
            assert c.post("/api/fleet/cerber/research").is_success
        # Prove the review reads the persisted record independently of the live site's cache.
        app.state.fleet.research.clear()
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
        assert c.post("/api/fleet/cerber/research").is_success
        assert c.post(DRILL + "/finish", json=CONSENT).json()["evidence"] == evidence
        app.state.test_medic.connect(c, "cerber-02")
        assert c.post("/api/fleet/cerber-02/drill/finish", json=CONSENT).is_success
        assert seen[1]["R0"]["status"] == "no_saved_lookup" and "R1" not in seen[1]
    with TestClient(gateway(tmp_path, TestLink()), base_url=BASE) as c:
        c.app.state.test_medic.login(c)
        archived = c.get(
            DRILL + "/reports", params={"mission_id": frozen["mission_id"]}
        ).json()
        assert (
            archived["after_action"]["evidence"]["R1"]["quoted_excerpt"]
            == "Evening exercise"
        )
