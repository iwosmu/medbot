"""Operator-reviewed exercise handoffs, isolated from the mission's raw observations."""

import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI, Request

from medbot import fleet_handoffs, fleet_partners
from medbot.fleet import Fleet
from medbot.fleet_events import FleetRecorder
from medbot.fleet_handoffs import FleetHandoffs, mount_handoffs

ROBOT = "cerber"
BASE = f"/api/fleet/{ROBOT}/brief"
SOURCE = {
    "id": "S1",
    "title": "Exercise entrance",
    "url": "https://example.org/site-map",
    "snippet": "Excluded excerpt.",
}


@dataclass
class Rig:
    app: FastAPI
    fleet: Fleet
    handoffs: FleetHandoffs
    account: object
    sequence: int = 0

    def browser(self):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://localhost"
        )

    async def login(self, browser):
        login = await browser.post(
            "/api/auth/login",
            json={"username": "medic", "password": self.account.password},
        )
        assert login.is_success
        verified = await browser.post(
            "/api/auth/login/verify", json={"code": self.account.latest}
        )
        assert verified.is_success


@pytest.fixture
async def rig(tmp_path, enrolled_medic):
    recorder = FleetRecorder(tmp_path / "private.sqlite")
    trusted = lambda headers: (
        headers.get("host") == "localhost"
        and headers.get("origin", "http://localhost") == "http://localhost"
    )
    fleet = Fleet(trusted, None, None, auth=enrolled_medic.auth, recorder=recorder)
    app = FastAPI()
    fleet.auth.mount(app, trusted, fleet.missions.__contains__)
    handoffs = mount_handoffs(app, fleet)
    test_app = Rig(app, fleet, handoffs, enrolled_medic)

    @app.post("/fixture/draft")
    async def prepare(request: Request):
        test_app.sequence += 1
        generated = {
            "summary": f"Exercise entrance {test_app.sequence} [S1].",
            "unknowns": ["Confirm the route."],
            "source_ids": ["S1", "O1", "F1"],
            "model": "test-model",
            "observations": {"O1": "Private input"},
            "mission_context": {"A7": {"account": "Private notebook entry"}},
            "image_base64": "Private photo",
            "transcript": "Private transcript",
        }
        return {
            "draft_id": handoffs.draft(
                request, ROBOT, generated, [SOURCE, {**SOURCE, "id": "S2"}]
            )
        }

    @app.get("/fixture/approved")
    async def visible(request: Request):
        fleet.require_app(request)
        return await handoffs.approved(ROBOT)

    await recorder.start()
    try:
        yield test_app
    finally:
        await recorder.stop()


async def test_explicit_approval_shares_only_reviewed_output_with_second_browser(rig):
    async with rig.browser() as author, rig.browser() as colleague:
        await rig.login(author)
        await rig.login(colleague)
        draft = (await author.post("/fixture/draft")).json()
        assert (await colleague.get("/fixture/approved")).json() is None
        assert (await colleague.post(BASE + "/approve", json=draft)).status_code == 404
        assert (
            await author.post(
                BASE + "/approve", json={**draft, "summary": "replacement"}
            )
        ).status_code == 422
        assert (
            await author.post(
                BASE + "/approve",
                json=draft,
                headers={"origin": "http://other.invalid"},
            )
        ).status_code == 403
        approved, again = await asyncio.gather(
            *(author.post(BASE + "/approve", json=draft) for _ in range(2))
        )
        assert approved.is_success and approved.json() == again.json()
        record = approved.json()
        assert (
            record["status"] == "approved"
            and record["kind"] == "exercise_logistics"
            and record["approved_at"]
        )
        assert (
            record["summary"] == "Exercise entrance 1 [S1]."
            and record["mission_id"] == rig.fleet.missions[ROBOT]
        )
        assert (await colleague.get("/fixture/approved")).json() == record
        assert await FleetHandoffs(rig.fleet).approved(ROBOT) == record
        assert record["sources"] == [
            {key: SOURCE[key] for key in ("id", "title", "url")}
        ]
        assert "Private" not in json.dumps(record) and "Excluded" not in json.dumps(
            record
        )
        assert draft["draft_id"] not in json.dumps(record)
        assert (await author.post("/api/auth/logout")).is_success
        assert (await author.post(BASE + "/approve", json=draft)).status_code == 401
    rows = await rig.fleet.recorder.timeline(rig.fleet.missions[ROBOT])
    assert [r["kind"] for r in rows] == ["handoff_reviewed"]
    assert "Exercise entrance" not in json.dumps(rows)


async def test_latest_visible_and_old_draft_never_overwrites_newer_approval(
    rig,
):
    async with rig.browser() as author:
        await rig.login(author)
        older = (await author.post("/fixture/draft")).json()
        newer = (await author.post("/fixture/draft")).json()
        other_robot = next(key for key in rig.fleet.missions if key != ROBOT)
        assert (
            await author.post(f"/api/fleet/{other_robot}/brief/approve", json=older)
        ).status_code == 404
        assert (await author.post(BASE + "/approve", json=older)).is_success
        current = (await author.post(BASE + "/approve", json=newer)).json()
        assert (await author.post(BASE + "/approve", json=older)).status_code == 409
        assert (await author.get("/fixture/approved")).json() == current
        rig.fleet.missions[ROBOT] = "replacement-mission"
        assert (await author.post(BASE + "/approve", json=newer)).status_code == 404
        assert (await author.get("/fixture/approved")).json() is None
        with sqlite3.connect(rig.fleet.recorder.db) as db:
            assert db.execute("SELECT COUNT(*) FROM handoff_revisions").fetchone() == (
                2,
            )


async def test_draft_expires_and_storage_failure_allows_retry_without_leaking_details(
    rig, monkeypatch
):
    async with rig.browser() as author:
        await rig.login(author)
        monkeypatch.setattr(fleet_handoffs, "DRAFT_TTL", 0.01)
        expired = (await author.post("/fixture/draft")).json()
        await asyncio.sleep(0.03)
        assert (await author.post(BASE + "/approve", json=expired)).status_code == 404
        monkeypatch.setattr(fleet_handoffs, "DRAFT_TTL", 300)
        fresh = (await author.post("/fixture/draft")).json()
        with monkeypatch.context() as patch:

            def unavailable(*_args):
                raise sqlite3.OperationalError("private storage failure details")

            patch.setattr(rig.handoffs, "_save", unavailable)
            failure = await author.post(BASE + "/approve", json=fresh)
            assert failure.status_code == 503 and "private" not in failure.text
            assert (await author.get("/fixture/approved")).json() is None
        assert (await author.post(BASE + "/approve", json=fresh)).is_success


async def test_readback_belongs_to_one_revision_and_ledger_commit(rig, monkeypatch):
    target = f"/api/auth/robots/{ROBOT}"
    async with rig.browser() as medic, rig.browser() as colleague:
        await rig.login(medic)
        await rig.login(colleague)
        assert (await medic.post(target + "/challenge")).is_success
        assert (
            await medic.post(target + "/verify", json={"code": rig.account.latest})
        ).is_success

        draft = (await medic.post("/fixture/draft")).json()

        # An outbox failure must roll back the private mutation, including on first creation.
        def unavailable(*args):
            raise sqlite3.OperationalError("outbox unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(rig.fleet.recorder, "store_handoff_event", unavailable)
            assert (await medic.post(BASE + "/approve", json=draft)).status_code == 503
            assert (await medic.get("/fixture/approved")).json() is None
        approved = (await medic.post(BASE + "/approve", json=draft)).json()
        payload = {"revision_id": approved["revision_id"], "confirmed": True}
        ack = BASE + "/acknowledge"
        assert (await colleague.post(ack, json=payload)).status_code == 403
        assert (await colleague.get(BASE + "/history")).status_code == 403
        assert (
            await medic.post(ack, json={**payload, "confirmed": False})
        ).status_code == 422
        with monkeypatch.context() as patch:
            patch.setattr(rig.fleet.recorder, "store_handoff_event", unavailable)
            assert (await medic.post(ack, json=payload)).status_code == 503
            assert "receipt" not in (await medic.get("/fixture/approved")).json()

        first, second = await asyncio.gather(
            *(medic.post(ack, json=payload) for _ in range(2))
        )
        assert first.is_success and first.json() == second.json()
        assert first.json()["receipt"]["source"] == "operator_reported_readback"
        new_draft = (await medic.post("/fixture/draft")).json()
        later = (await medic.post(BASE + "/approve", json=new_draft)).json()
        assert (await medic.post(ack, json=payload)).status_code == 409
        assert "receipt" not in later
        monkeypatch.setattr(fleet_handoffs, "HISTORY_PAGE", 1)
        page = (await medic.get(BASE + "/history")).json()
        assert (
            page["revisions"] == [later] and page["next_before"] == later["revision_id"]
        )
        older = (
            await medic.get(BASE + "/history", params={"before": page["next_before"]})
        ).json()
        assert older == {"revisions": [first.json()], "next_before": None}
        assert (
            await medic.get(BASE + "/history", params={"mission_id": "unrelated"})
        ).json()["revisions"] == []

        mission = rig.fleet.missions[ROBOT]
        with sqlite3.connect(rig.fleet.recorder.db) as db:
            events = [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT body FROM events WHERE mission_id=? ORDER BY row_num",
                    (mission,),
                )
            ]
            db.execute("CREATE TABLE drill_reviews(mission, robot)")
            db.execute("INSERT INTO drill_reviews VALUES (?, ?)", (mission, ROBOT))
        assert [e["kind"] for e in events] == [
            "handoff_reviewed",
            "handoff_acknowledged",
            "handoff_reviewed",
        ]
        assert (
            events[0]["correlation_id"]
            == events[1]["correlation_id"]
            != events[2]["correlation_id"]
        )
        assert (
            events[1]["captured_at"]
            == first.json()["receipt"]["recorded_at"].replace("T", " ")[:-6]
        )
        assert (
            await medic.post(ack, json={**payload, "revision_id": later["revision_id"]})
        ).status_code == 409
        newest = (await medic.post("/fixture/draft")).json()
        assert (await medic.post(BASE + "/approve", json=newest)).status_code == 409


async def test_legacy_approval_survives_first_revision_without_inventing_history(rig):
    mission = rig.fleet.missions[ROBOT]
    legacy = {
        "robot_id": ROBOT,
        "mission_id": mission,
        "approved_at": "2026-01-01T10:00:00Z",
        "summary": "Retained historic brief.",
        "source_ids": ["A1"],
    }
    with sqlite3.connect(rig.fleet.recorder.db) as db:
        db.execute(
            "CREATE TABLE approved_handoffs(mission_id PRIMARY KEY, issued_ns, brief)"
        )
        db.execute(
            "INSERT INTO approved_handoffs VALUES (?, ?, ?)",
            (mission, 12, json.dumps(legacy)),
        )
    async with rig.browser() as medic:
        await rig.login(medic)
        previous = (await medic.get("/fixture/approved")).json()
        assert previous["summary"] == legacy["summary"] and "receipt" not in previous
        draft = (await medic.post("/fixture/draft")).json()
        current = (await medic.post(BASE + "/approve", json=draft)).json()
        history = rig.handoffs._history(mission, ROBOT, 10)
        assert history == [current, previous]
        assert len(await rig.fleet.recorder.timeline(mission)) == 1


@asynccontextmanager
async def mission_browsers(enrolled_medic, tmp_path):
    from medbot.app import create_app
    from medbot.fleet_sites import SimulatedLink

    app = create_app(
        SimulatedLink(),
        "rtsp://127.0.0.1:1/test",
        8000,
        spawn_video=False,
        auth=enrolled_medic.auth,
        recorder=FleetRecorder(tmp_path / "mission.sqlite"),
    )
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8000"
        ) as author,
        httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8000"
        ) as colleague,
    ):
        for browser in (author, colleague):
            assert (
                await browser.post(
                    "/api/auth/login",
                    json={"username": "medic", "password": enrolled_medic.password},
                )
            ).is_success
            assert (
                await browser.post(
                    "/api/auth/login/verify", json={"code": enrolled_medic.latest}
                )
            ).is_success
        target = f"/api/auth/robots/{ROBOT}"
        assert (await author.post(target + "/challenge")).is_success
        assert (
            await author.post(target + "/verify", json={"code": enrolled_medic.latest})
        ).is_success
        yield app.state.fleet, author, colleague


PIN = {"latitude": 52.5, "longitude": 13.4}


def venue_lookup(sequence):
    return {
        "venue": "Exercise hall",
        "sources": [{**SOURCE, "url": f"https://example.org/entrance-{sequence}"}],
        "retrieved_at": f"2026-11-29T10:0{sequence}:00Z",
        "location_context": {"method": "nearby", "origin": "manual_pin"},
    }


async def test_assembled_mission_receives_handoff_only_after_author_confirms(
    enrolled_medic, tmp_path, monkeypatch
):
    contexts = []
    lookups = []
    private_account = "The staged participant described waiting beneath the clock."
    current_observation = "Operator saw an exercise marker."

    async def lookup(pin):
        assert pin["origin"] == "manual_pin"
        result = venue_lookup(len(lookups) + 1)
        lookups.append(result)
        return result

    async def generate(
        venue, observations, sources, *, image_jpeg, mission_context=None
    ):
        if mission_context is None:  # Notebook entry created by the verified author.
            assert any(private_account in text for text in observations)
            return {
                "summary": "An account was recorded [O1].",
                "source_ids": ["O1"],
                "unknowns": [],
            }
        assert image_jpeg is None and observations == [current_observation]
        assert venue == lookups[-1]["venue"] and sources == lookups[-1]["sources"]
        assert mission_context["A10"]["researched_at"] == lookups[-1]["retrieved_at"]
        contexts.append(mission_context)
        summary = "The operator saw the exercise marker [O1]. A visitor map is published [S1]."
        ids = ["O1", "S1"]
        if "A7" in mission_context:
            summary += " The participant submitted an account [A7]."
            ids.append("A7")
        return {"summary": summary, "source_ids": ids, "unknowns": []}

    monkeypatch.setattr(fleet_partners, "research_location", lookup)
    monkeypatch.setattr(fleet_partners, "logistics_brief", generate)
    async with mission_browsers(enrolled_medic, tmp_path) as (fleet, author, colleague):
        notes = f"/api/fleet/{ROBOT}/notes"
        saved = await author.post(
            notes, json={"consent": True, "conversation_outcome": private_account}
        )
        assert saved.is_success and saved.json()["status"] == "saved"
        assert (await colleague.get(notes)).status_code == 403

        body = {
            "location": PIN,
            "drill_consent": True,
            "observation": current_observation,
        }
        app_only = await colleague.post(BASE, json=body)
        assert app_only.is_success and not {"A6", "A7", "A8", "A9"}.intersection(
            contexts[0]
        )
        assert private_account not in json.dumps(contexts[0])
        generated = await author.post(BASE, json=body)
        assert generated.is_success and len(lookups) == 2
        assert private_account in json.dumps(contexts[1]["A7"])
        assert (
            "mission_context" not in generated.json()
            and private_account not in generated.text
        )
        overview = f"/api/fleet/{ROBOT}/overview"
        assert (await colleague.get(overview)).json()["approved_handoff"] is None

        draft = {"draft_id": generated.json()["draft_id"]}
        approved = await author.post(BASE + "/approve", json=draft)
        assert approved.is_success
        shared = (await colleague.get(overview)).json()["approved_handoff"]
        assert shared == approved.json() == await FleetHandoffs(fleet).approved(ROBOT)
        assert (
            shared["summary"] == generated.json()["summary"]
            and "A7" in shared["source_ids"]
        )
        assert (
            shared["researched_at"]
            == generated.json()["researched_at"]
            == lookups[1]["retrieved_at"]
        )
        assert shared["sources"] == [
            {
                "id": "S1",
                "title": SOURCE["title"],
                "url": lookups[1]["sources"][0]["url"],
            }
        ]
        assert all(
            text not in json.dumps(shared)
            for text in (
                private_account,
                current_observation,
                SOURCE["snippet"],
                "mission_context",
                lookups[0]["sources"][0]["url"],
            )
        )
        # An approved citation must resolve to its evidence at generation time,
        # even when a later note or fresh venue search changes the live context.
        evidence_path = BASE + "/history/" + shared["revision_id"] + "/evidence"
        assert (await colleague.get(evidence_path)).status_code == 403
        pinned = (await author.get(evidence_path)).json()
        assert set(pinned["evidence"]) == {"A7", "O1", "S1"}
        assert pinned["evidence"]["A7"] == contexts[1]["A7"]
        assert pinned["evidence"]["O1"]["observed"] == current_observation
        assert pinned["evidence"]["S1"]["excerpt"] == SOURCE["snippet"]
        with sqlite3.connect(fleet.recorder.db) as db:
            research = fleet.recorder.venue_research_at_finish(
                db, fleet.missions[ROBOT], ROBOT
            )
        assert research["R0"]["retrieved_at"] == shared["researched_at"]
        assert research["R1"]["url"] == lookups[-1]["sources"][0]["url"]
        assert (
            await author.get(evidence_path, params={"mission_id": "other"})
        ).status_code == 404
        assert (await colleague.get(overview)).json()["approved_handoff"] == shared
        events = await fleet.recorder.timeline(fleet.missions[ROBOT])
        ready = [
            row["correlation_id"] for row in events if row["kind"] == "handoff_ready"
        ]
        approved_ids = [
            row["correlation_id"] for row in events if row["kind"] == "handoff_reviewed"
        ]
        assert len(set(ready)) == 2 and approved_ids == [ready[-1]]
        assert private_account not in json.dumps(events)


@pytest.mark.parametrize("revoke_during", ["lookup", "generation"])
async def test_grant_loss_during_provider_call_discards_draft(
    enrolled_medic, tmp_path, monkeypatch, revoke_during
):
    calls = []

    async def revoke():
        assert (await author.post(f"/api/auth/robots/{ROBOT}/disconnect")).is_success

    async def lookup(pin):
        calls.append("lookup")
        if revoke_during == "lookup":
            await revoke()
        return venue_lookup(1)

    async def generate(venue, observations, sources, *, image_jpeg, mission_context):
        calls.append("generation")
        assert "A6" in mission_context
        await revoke()
        return {
            "summary": "Mission started [A1].",
            "source_ids": ["A1"],
            "unknowns": [],
        }

    monkeypatch.setattr(fleet_partners, "research_location", lookup)
    monkeypatch.setattr(fleet_partners, "logistics_brief", generate)
    async with mission_browsers(enrolled_medic, tmp_path) as (fleet, author, _):
        response = await author.post(
            BASE, json={"location": PIN, "drill_consent": True}
        )
        assert response.status_code == 403 and "summary" not in response.json()
        assert calls == (
            ["lookup"] if revoke_during == "lookup" else ["lookup", "generation"]
        )
        assert not fleet.handoffs._drafts
        events = await fleet.recorder.timeline(fleet.missions[ROBOT])
        assert not any(row["kind"] == "handoff_ready" for row in events)


async def test_private_draft_approval_requires_its_original_robot_grant(
    enrolled_medic, tmp_path, monkeypatch
):
    async def lookup(pin):
        return venue_lookup(1)

    async def generate(venue, observations, sources, *, image_jpeg, mission_context):
        return {
            "summary": "Mission started [A1].",
            "source_ids": ["A1"],
            "unknowns": [],
        }

    monkeypatch.setattr(fleet_partners, "research_location", lookup)
    monkeypatch.setattr(fleet_partners, "logistics_brief", generate)
    async with mission_browsers(enrolled_medic, tmp_path) as (fleet, author, colleague):
        body = {"location": PIN, "drill_consent": True}
        response = await author.post(BASE, json=body)
        assert response.is_success
        private_draft = {"draft_id": response.json()["draft_id"]}
        grant = fleet.handoffs._drafts[private_draft["draft_id"]].robot_grant
        assert grant and grant not in response.text

        target = f"/api/auth/robots/{ROBOT}"
        assert (await author.post(target + "/disconnect")).is_success
        assert (
            await author.post(BASE + "/approve", json=private_draft)
        ).status_code == 403
        assert (await author.post(target + "/challenge")).is_success
        assert (
            await author.post(target + "/verify", json={"code": enrolled_medic.latest})
        ).is_success
        assert (
            await author.post(BASE + "/approve", json=private_draft)
        ).status_code == 403
        assert await fleet.handoffs.approved(ROBOT) is None

        response = await colleague.post(BASE, json=body)
        assert response.is_success
        approved = await colleague.post(
            BASE + "/approve", json={"draft_id": response.json()["draft_id"]}
        )
        assert approved.is_success and "robot_grant" not in approved.json()


async def test_finished_mission_does_not_spend_on_new_handoff(
    enrolled_medic, tmp_path, monkeypatch
):
    async def no_calls(*args, **kwargs):
        pytest.fail("Closed mission requested new research or model inference")

    monkeypatch.setattr(fleet_partners, "research_location", no_calls)
    monkeypatch.setattr(fleet_partners, "logistics_brief", no_calls)
    async with mission_browsers(enrolled_medic, tmp_path) as (fleet, author, colleague):
        fleet.drill_reports._finished.add(fleet.missions[ROBOT])
        assert (await colleague.get(f"/api/fleet/{ROBOT}/overview")).json()[
            "mission_finished"
        ]
        for browser in (author, colleague):
            response = await browser.post(
                BASE, json={"location": PIN, "drill_consent": True}
            )
            assert response.status_code == 409
