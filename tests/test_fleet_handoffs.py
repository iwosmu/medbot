"""Operator-reviewed exercise handoffs, isolated from the mission's raw observations."""

import asyncio
from dataclasses import dataclass
import json
import sqlite3

import httpx
import pytest
from fastapi import FastAPI, Request

from medbot import fleet_handoffs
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


async def test_only_latest_is_persisted_and_old_draft_never_overwrites_newer_approval(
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
            assert db.execute("SELECT COUNT(*) FROM approved_handoffs").fetchone() == (
                1,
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


async def test_assembled_mission_receives_handoff_only_after_author_confirms(
    enrolled_medic, tmp_path, monkeypatch
):
    from medbot import fleet_partners
    from medbot.app import create_app
    from medbot.fleet_sites import SimulatedLink

    async def staged_brief(venue, observations, sources, *, image_jpeg):
        assert observations and image_jpeg is None
        return {
            "summary": "Verify the staged visitor entrance [O1].",
            "source_ids": ["O1"],
            "unknowns": [],
        }

    monkeypatch.setattr(fleet_partners, "logistics_brief", staged_brief)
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
        generated = await author.post(
            BASE,
            json={"observation": "A fictional sign is present.", "drill_consent": True},
        )
        assert generated.is_success
        draft = {"draft_id": generated.json()["draft_id"]}
        overview = f"/api/fleet/{ROBOT}/overview"
        assert (await colleague.get(overview)).json()["approved_handoff"] is None
        approved = await author.post(BASE + "/approve", json=draft)
        assert approved.is_success
        shared = (await colleague.get(overview)).json()["approved_handoff"]
        assert (
            shared == approved.json()
            and shared["summary"] == generated.json()["summary"]
        )
        assert "observations" not in shared
