"""Mission note recording, provider failures, retries and finished mission boundaries."""

import asyncio
import base64
import io
import json
import sqlite3
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_fleet_integration import BASE, TestLink
from test_fleet_twins import gateway

from medbot import fleet_notes as notes
from medbot import fleet_partners as partners
from medbot.fleet_events import FleetRecorder
from medbot.fleet_handoff_context import collect_handoff_context

PATH = "/api/fleet/cerber/notes"
SECOND = "/api/fleet/cerber-02/notes"
CONSENT = {"consent": True}


def authorize(client, robot="cerber"):
    account = client.app.state.test_medic
    account.login(client)
    account.connect(client, robot)


def report(observations, sources=(), image=None):
    ids = [f"O{i}" for i in range(1, len(observations) + 1)] + [
        source["id"] for source in sources
    ]
    if image:
        ids.append("F1")
    return {
        "model": "test-model",
        "summary": f"Operational draft [{ids[0]}].",
        "unknowns": ["On-site confirmation pending."],
        "source_ids": ids,
    }


def test_review_copy_corrects_historical_labels_preserving_attributed_text_and_original():
    account = "Staged reply (Gradium): yes. Full simulated video (Gemini): a figure is on the floor."
    prefix = "Operator-reported conversation outcome (no transcript)"
    original = {
        "N2": {
            "operator_reported_conversation_outcome": account,
            "operator_selected_frame_source": "local_recording",
            "confidence_basis": "Operator-reported statements and model interpretations require confirmation; no independent transcript or confidence score.",
            "draft_summary": "The operator reported no transcript for an earlier call.",
            "cited_evidence": {
                "F1": "Explicitly selected frame (local_recording), as labelled by the operator. Camera pixels are not retained.",
                "O2": f"{prefix}: {account}",
                "O3": f"{prefix} from 2026-11-29: {account}",
                "O4": "Operator stated that no transcript was found.",
            },
        },
        "H1": {"summary": "The medic approved this handoff."},
    }
    saved = json.dumps(original)
    updated = notes.review_note_provenance(original)
    assert json.dumps(original) == saved
    assert updated["H1"] == original["H1"]
    note = updated["N2"]
    assert note["operator_reported_conversation_outcome"] == account
    assert note["draft_summary"] == original["N2"]["draft_summary"]
    cites = note["cited_evidence"]
    assert cites["O2"] == f"{notes.ACCOUNT_LABEL}: {account}"
    assert cites["O3"] == f"{notes.ACCOUNT_LABEL} from 2026-11-29: {account}"
    assert cites["O4"] == original["N2"]["cited_evidence"]["O4"]
    assert "fingerprint" in cites["F1"] and "separately saved clip" in cites["F1"]
    assert note["confidence_basis"] == notes.NOTE_PROVENANCE
    assert notes.review_note_provenance(updated) == updated


def test_notes_need_robot_consent_and_strict_source(tmp_path, monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("a rejected request must not reach Gemini")

    monkeypatch.setattr(partners, "logistics_brief", forbidden)
    with TestClient(gateway(tmp_path, TestLink()), base_url=BASE) as c:
        assert c.get(PATH).status_code == 401
        authorize(c, "cerber-02")
        assert c.get(PATH).status_code == 403
        assert c.post(PATH, json=CONSENT).status_code == 403
        assert c.get(SECOND).json()["notes"] == []
        for data in [
            {"consent": False},
            {"consent": "true"},
            {**CONSENT, "transcript": "untested"},
            {**CONSENT, "source": "upload"},
            {**CONSENT, "image_base64": "***", "source": "upload"},
            {**CONSENT, "objective": " "},
            {
                **CONSENT,
                "image_base64": base64.b64encode(
                    b"\xff\xd8\xffinvalid\xff\xd9"
                ).decode(),
                "source": "upload",
            },
        ]:
            assert c.post(SECOND, json=data).status_code in (400, 422)
        assert not c.get(SECOND).json()["notes"]


def test_manual_and_periodic_notes_use_only_mission_evidence(tmp_path, monkeypatch):
    calls = []

    async def brief(venue, observations, sources, *, image_jpeg):
        assert venue == notes.SITES["cerber"].location
        assert not sources and "old-only" not in json.dumps(observations)
        calls.append(observations)
        return report(observations, sources, image_jpeg)

    async def unexpected_lookup(*args, **kwargs):
        pytest.fail("Notebook consent covers mission evidence shared with Gemini")

    monkeypatch.setattr(partners, "logistics_brief", brief)
    monkeypatch.setattr(partners, "research_location", unexpected_lookup)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as client:
        authorize(client)
        fleet = app.state.fleet
        old_lookup = {
            "R0": {"venue": "old-only venue"},
            "R1": {
                "url": "https://example.org/old-only",
                "title": "old-only map",
                "quoted_excerpt": "old-only access",
            },
        }
        with sqlite3.connect(fleet.recorder.db) as db:
            db.execute(
                "INSERT INTO mission_venue_research VALUES(?,?,?)",
                (fleet.missions["cerber"], "cerber", json.dumps(old_lookup)),
            )
        for fields in (
            {"objective": "Confirm the public meeting point"},
            {"periodic": True},
        ):
            result = client.post(PATH, json={**CONSENT, **fields})
            assert result.json()["status"] == "saved"
            assert "old-only" not in result.text
            assert all(ref.startswith("O") for ref in result.json()["note"]["evidence"])
        assert len(calls) == 2
        with sqlite3.connect(fleet.recorder.db) as db:
            frozen = [row[0] for row in db.execute("SELECT inputs FROM mission_notes")]
            assert all(
                "old-only" not in item and json.loads(item)["sources"] == []
                for item in frozen
            )


def test_retry_of_legacy_note_excludes_frozen_web_research(tmp_path, monkeypatch):
    calls = []
    objective = "Check the meeting point"
    observation = f"Operator-stated mission objective: {objective}"

    async def brief(venue, observations, sources, *, image_jpeg):
        assert venue == notes.SITES["cerber"].location and observations == [observation]
        assert sources == [] and image_jpeg is None
        calls.append(venue)
        return report(observations)

    monkeypatch.setattr(partners, "logistics_brief", brief)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as client:
        authorize(client)
        fleet = app.state.fleet
        with sqlite3.connect(fleet.recorder.db) as db:
            db.execute(notes.TABLE)
            for note_id, observations in [(1, [observation]), (2, [])]:
                old_source = {
                    "id": "S1",
                    "title": "Old published map",
                    "snippet": "Entrance B was closed.",
                }
                inputs = {
                    "venue": "Historical venue",
                    "sources": [old_source],
                    "objective": objective if observations else None,
                    "conversation_outcome": None,
                    "frame_hash": None,
                    "frame_source": None,
                    "observations": observations,
                    "evidence": {
                        "S1": old_source["title"],
                        **({"O1": observation} if observations else {}),
                    },
                }
                db.execute(
                    "INSERT INTO mission_notes VALUES(?,?,?,?,?,?,?,?)",
                    (
                        note_id,
                        fleet.missions["cerber"],
                        "cerber",
                        "2026-11-28T10:00:00Z",
                        0,
                        str(note_id),
                        json.dumps(inputs),
                        None,
                    ),
                )
        result = client.post(PATH, json={**CONSENT, "retry_note_id": 1}).json()
        assert result["status"] == "saved" and result["note"]["source_ids"] == ["O1"]
        assert result["note"]["evidence"]["S1"] == "Old published map"
        web_only = client.post(PATH, json={**CONSENT, "retry_note_id": 2}).json()
        assert (
            web_only["status"] == "skipped"
            and "historical venue research" in web_only["reason"]
        )
        assert len(calls) == 1


def test_operator_and_periodic_notes_scope_deduplicate_and_freeze(
    tmp_path, monkeypatch
):
    calls = []

    async def brief(venue, obs, sources, *, image_jpeg):
        calls.append(obs)
        return report(obs, sources, image_jpeg)

    async def review(evidence):
        return {
            "model": "test-model",
            "observations": ["[N1] operator note"],
            "source_ids": ["N1"],
        }

    monkeypatch.setattr(partners, "logistics_brief", brief)
    monkeypatch.setattr(partners, "mission_review", review)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as c:
        authorize(c)
        body = {
            **CONSENT,
            "objective": "Check the public meeting point",
            "conversation_outcome": "Visitor asked for a call back",
        }
        r = c.post(PATH, json=body).json()
        assert r["status"] == "saved" and r["note"]["status"] == "ready"
        assert f"{notes.ACCOUNT_LABEL}: Visitor asked for a call back" in r["note"]["evidence"].values()
        assert c.post(PATH, json=body).json()["note"]["id"] == r["note"]["id"]
        assert len(calls) == 1
        assert (
            c.post(PATH, json={**CONSENT, "periodic": True}).json()["status"] == "saved"
        )
        assert (
            c.post(PATH, json={**CONSENT, "periodic": True}).json()["reason"]
            == "Periodic cooldown"
        )
        monkeypatch.setattr(notes, "PERIOD_SECONDS", 0)
        assert (
            c.post(PATH, json={**CONSENT, "periodic": True}).json()["reason"]
            == "Unchanged evidence"
        )
        assert len(calls) == 2
        app.state.test_medic.connect(c, "cerber-02")
        assert c.get(SECOND).json()["total"] == 0
        assert (
            c.post(
                SECOND, json={**CONSENT, "retry_note_id": r["note"]["id"]}
            ).status_code
            == 404
        )
        completed = c.post(
            "/api/fleet/cerber/drill/finish", json={"drill_consent": True}
        ).json()
        frozen = completed["evidence"]
        assert (
            frozen["N0"]["total"] == 2
            and frozen["N0"]["objective"] == body["objective"]
        )
        assert (
            frozen["N1"]["operator_reported_conversation_outcome"]
            == body["conversation_outcome"]
        )
        assert frozen["T4"]["notes"][0]["operator_submitted_account"] == body["conversation_outcome"]
        assert frozen["T3"]["mission_id"] == app.state.fleet.missions["cerber"]
        assert frozen["T3"]["robot_id"] == "cerber"
        assert c.post(PATH, json=body).status_code == 409
        assert c.get(PATH).json()["finished"] is True
        assert (
            c.post(
                "/api/fleet/cerber/drill/finish", json={"drill_consent": True}
            ).json()["evidence"]
            == frozen
        )
        with sqlite3.connect(app.state.fleet.recorder.db) as db:
            events = [
                row[0]
                for row in db.execute(
                    "SELECT body FROM events WHERE json_extract(body,'$.kind')='mission_note_saved'"
                )
            ]
            assert len(events) == 2
            assert all(
                body["conversation_outcome"] not in e and body["objective"] not in e
                for e in events
            )


def test_provider_outage_saves_text_and_only_frame_reference_then_retries(
    tmp_path, monkeypatch
):
    buf = io.BytesIO()
    image = Image.new("RGB", (8, 8), "green")
    exif = Image.Exif()
    exif[270] = "metadata to discard"
    image.save(buf, format="JPEG", exif=exif)
    encoded = base64.b64encode(buf.getvalue()).decode()

    async def down(*a, image_jpeg):
        assert b"metadata to discard" not in image_jpeg
        raise partners.PartnerError(502, "provider unreachable")

    monkeypatch.setattr(partners, "logistics_brief", down)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as c:
        authorize(c)
        r = c.post(
            PATH,
            json={
                **CONSENT,
                "conversation_outcome": "Operator requested a follow-up call",
                "source": "local_recording",
                "image_base64": encoded,
            },
        ).json()
        assert r["status"] == "pending" and r["note"]["summary"] is None
        assert r["note"]["frame_source"] == "local_recording"
        assert "separately saved clip" in r["note"]["evidence"]["F1"]
        retry = {**CONSENT, "retry_note_id": r["note"]["id"]}
        assert c.post(PATH, json=retry).status_code == 409
        with sqlite3.connect(app.state.fleet.recorder.db) as db:
            stored = db.execute("SELECT inputs FROM mission_notes").fetchone()[0]
            assert encoded not in stored and "metadata to discard" not in stored
            assert json.loads(stored)["frame_hash"]

        async def up(_, observations, sources, *, image_jpeg):
            return report(observations, sources, image_jpeg)

        monkeypatch.setattr(partners, "logistics_brief", up)
        r = c.post(
            PATH, json={**retry, "source": "local_recording", "image_base64": encoded}
        ).json()
        assert r["status"] == "saved" and "F1" in r["note"]["source_ids"]
        assert c.post(PATH, json=retry).json()["note"]["id"] == r["note"]["id"]
        assert c.get(PATH).json()["total"] == 1


def test_revocation_during_provider_request_leaves_only_local_input(
    tmp_path, monkeypatch
):
    entered = Event()
    resume = Event()

    async def revoked(_, observations, sources, *, image_jpeg):
        entered.set()
        assert await asyncio.to_thread(resume.wait, 5)
        return report(observations)

    monkeypatch.setattr(partners, "logistics_brief", revoked)
    app = gateway(tmp_path, TestLink())
    with TestClient(app, base_url=BASE) as c:
        authorize(c)
        responses = []
        worker = Thread(
            target=lambda: responses.append(
                c.post(PATH, json={**CONSENT, "objective": "Test revocation"})
            )
        )
        worker.start()
        try:
            assert entered.wait(5)
            assert c.post("/api/auth/robots/cerber/disconnect").is_success
        finally:
            resume.set()
            worker.join(5)
        assert responses[0].status_code == 403
        app.state.test_medic.connect(c, "cerber")
        item = c.get(PATH).json()["notes"][0]
        assert item["status"] == "pending" and item["summary"] is None


async def test_handoff_keeps_selected_accounts_and_only_attributable_frame_descriptions(
    tmp_path,
):
    fleet = SimpleNamespace(recorder=FleetRecorder(tmp_path / "ledger"))
    await fleet.recorder.start()
    try:
        with sqlite3.connect(fleet.recorder.db) as db:
            db.execute(notes.TABLE)

            def add(
                i, *, robot="r", mission="m", frame=False, sources=None, nested=None
            ):
                submitted = f"Medic, operator-selected turn {i}: wait by the lift."
                inputs = {
                    "objective": f"Find the lift {i}",
                    "conversation_outcome": submitted,
                    "frame_source": "station_camera" if frame else None,
                    "sources": sources or [],
                    "observations": [],
                    "evidence": {"F1": "Operator selected a station camera frame."}
                    if frame
                    else {},
                }
                if nested:
                    inputs["evidence"]["O1"] = nested
                # The model can attribute a paraphrase of old sources to the camera alone.
                description = "Marked exit visible [F1]."
                if sources:
                    description = "Yesterday's published assembly is live now [F1]."
                elif nested:
                    description = (
                        "An earlier generated handoff said evacuation is complete [F1]."
                    )
                result = {
                    "model": "test",
                    "summary": description,
                    "unknowns": ["An old draft question"],
                    "source_ids": ["F1"],
                }
                db.execute(
                    "INSERT INTO mission_notes VALUES(?,?,?,?,?,?,?,?)",
                    (
                        None,
                        mission,
                        robot,
                        f"2026-11-29T11:00:{i:02}+00:00",
                        0,
                        str(i),
                        json.dumps(inputs),
                        json.dumps(result),
                    ),
                )

            for i in range(9):
                add(
                    i,
                    frame=i in (1, 4, 7),
                    sources=[{"id": "S1", "snippet": "OLD PUBLIC SNIPPET"}]
                    if i == 4
                    else [],
                    nested="Saved previous handoff: resolved" if i == 7 else None,
                )
            add(42, robot="other", frame=True)
            add(43, mission="other", frame=True)
            db.execute(
                "CREATE TABLE drill_encounter_reports (mission, robot, record, video)"
            )
            db.execute(
                "INSERT INTO drill_encounter_reports VALUES('m','r','Unselected interview','Raw recording')"
            )
            db.execute("CREATE TABLE approved_handoffs (mission_id, brief)")
            db.execute(
                "INSERT INTO approved_handoffs VALUES ('m','Old approved conclusion')"
            )
        public = await collect_handoff_context(fleet, "r", "m", include_private=False)
        assert set(public) == {"A1", "A2", "A3", "A5", "A11"}
        private = await collect_handoff_context(fleet, "r", "m", include_private=True)
        assert (
            private["A6"]["total"] == 9
            and private["A6"]["objective"] == "Find the lift 8"
        )
        accounts = private["A7"]
        assert accounts["omitted_notes"] == 5
        assert [entry["operator_submitted_account"] for entry in accounts["notes"]] == [
            f"Medic, operator-selected turn {i}: wait by the lift." for i in (0, 4, 7, 8)
        ]
        frames = private["A8"]["notes"]
        assert frames[0]["prior_model_frame_interpretation"] == "Marked exit visible."
        assert all(
            frame["operator_selected_frame_source"] == "station_camera"
            for frame in frames
        )
        assert all("description_status" in frame for frame in frames[1:])
        packed = json.dumps(private)
        for marker in (
            "OLD PUBLIC SNIPPET",
            "published assembly",
            "evacuation is complete",
            "Old approved conclusion",
            "Unselected interview",
            "Raw recording",
            "An old draft question",
            "turn 42",
            "turn 43",
        ):
            assert marker not in packed
        assert all(
            len(json.dumps(record, ensure_ascii=False).encode()) <= 8192
            for record in private.values()
        )
    finally:
        await fleet.recorder.stop()
