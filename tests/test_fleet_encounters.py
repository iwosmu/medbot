"""The staged actors stand by the same scan, permissions and robot pose as the map."""

import json
import math
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from fastapi.testclient import TestClient
from test_fleet_integration import BASE, SOCKET, TestLink
from test_fleet_twins import gateway, save_site
from test_twin_api import until
from test_twin_proof import a_map, house

from medbot.fleet_encounters import Actor, make_actors
from medbot.fleet_sites import SimulatedLink
from medbot.twin.planner import sight
from medbot.twin.sim import Twin


def test_actors_fit_their_floor_and_have_reachable_separate_viewpoints():
    twin = Twin(house())
    people = make_actors(twin, "first-mission")
    assert len(people) == 3
    assert [a.describe(twin) for a in people] == [
        a.describe(twin) for a in make_actors(twin, "first-mission")
    ]
    assert len({a.script["help"] for a in people}) == 3
    for actor in people:
        centre = (actor.x, actor.y)
        assert math.dist(centre, actor.approach) >= 1.2
        assert twin.mask.area_at(*twin.grid.cell(*actor.approach)) == twin.area
        assert sight(twin.grid, twin.mask, centre, actor.approach)


def test_distance_does_not_allow_dialogue_through_a_wall():
    cells = np.ones((120, 120), dtype=np.uint8)
    cells[10:, 60] = 2
    twin = Twin(a_map(cells, origin=(-3, -3)))
    twin.teleport(-0.75, 0)
    actor = Actor("actor-1", "Alex", "#123456", 0.75, 0, 0, (0.85, 1.3), {})
    assert actor.describe(twin)["distance_m"] < 2.2
    assert not actor.describe(twin)["nearby"]


def test_dialogue_requires_grant_nearby_robot_and_persists_each_scripted_turn_once(
    tmp_path,
):
    save_site(tmp_path, "reference", house())
    app = gateway(tmp_path, SimulatedLink())
    url = "/api/fleet/cerber/encounters"
    with TestClient(app, base_url=BASE) as client:
        assert client.get(url).status_code == 401
        app.state.test_medic.login(client)
        assert client.get(url).status_code == 403
        app.state.test_medic.connect(client, "cerber")
        roster = client.get(url).json()
        distant = next(a for a in roster["people"] if not a["nearby"])
        ask = f"{url}/{distant['id']}/ask"
        assert client.post(ask, json={"topic": "help"}).status_code == 409
        assert (
            client.post(ask, json={"topic": "help", "nearby": True}).status_code == 422
        )
        assert client.post(ask, json={"topic": "unsupported"}).status_code == 422
        assert (
            client.post(f"{url}/other/ask", json={"topic": "help"}).status_code == 404
        )
        with client.websocket_connect(SOCKET + "/ws/fleet/cerber/twin") as ws:
            assert ws.receive_json()["t"] == "hello"
            ws.receive_json()
            ws.send_json({"t": "teleport", **distant["approach"]})
            for _ in range(20):
                frame = ws.receive_json()
                if (
                    frame["t"] == "state"
                    and math.dist(
                        (frame["pose"]["x"], frame["pose"]["y"]),
                        (distant["approach"]["x"], distant["approach"]["y"]),
                    )
                    < 0.1
                ):
                    break
            else:
                raise AssertionError("The simulator did not reach the viewpoint.")
            response = client.post(ask, json={"topic": "check_in"})
            assert response.status_code == 200
            first = response.json()
            assert first["person"]["nearby"] and first["turn"]["answer"]
            assert client.post(ask, json={"topic": "check_in"}).json() == first
            assert client.post(ask, json={"topic": "help"}).status_code == 200
            assert len(app.state.fleet.encounters.evidence("cerber")[0]["turns"]) == 2
            assert not app.state.fleet.encounters.evidence("cerber-02")
            app.state.fleet.drill_reports = SimpleNamespace(finished=lambda _: True)
            assert client.post(ask, json={"topic": "message"}).status_code == 409
        assert client.get("/api/fleet/cerber-02/encounters").status_code == 403
    with sqlite3.connect(tmp_path / "events.sqlite") as db:
        replies = db.execute(
            "SELECT turn FROM exercise_dialogue WHERE mission_id=? ORDER BY rowid",
            (roster["mission_id"],),
        ).fetchall()
        assert len(replies) == 2 and json.loads(replies[0][0]) == first["turn"]
        events = [
            json.loads(body)
            for (body,) in db.execute(
                "SELECT body FROM events WHERE json_extract(body,'$.kind')='exercise_dialogue'"
            )
        ]
        assert len(events) == 2 and all(
            e["correlation_id"] == distant["id"] for e in events
        )


def test_physical_site_has_no_staged_actors(tmp_path):
    save_site(tmp_path, "reference", house())
    link = Mock(wraps=TestLink(), relay=False)
    app = gateway(tmp_path, link)
    with TestClient(app, base_url=BASE) as client:
        app.state.test_medic.login(client)
        app.state.test_medic.connect(client, "cerber")
        assert client.get("/api/fleet/cerber/encounters").status_code == 409


def test_finishing_a_moving_drill_freezes_pose_and_refuses_new_commands(tmp_path):
    save_site(tmp_path, "reference", house())
    app = gateway(tmp_path, SimulatedLink())
    base = "/api/fleet/cerber/twin"
    with TestClient(app, base_url=BASE) as client:
        app.state.test_medic.login(client)
        app.state.test_medic.connect(client, "cerber")
        with client.websocket_connect(SOCKET + "/ws/fleet/cerber/twin") as ws:
            ws.receive_json()
            ws.receive_json()
            assert (
                client.post(base + "/goto", json={"x": 4, "y": 3}).json()["t"] == "path"
            )
            app.state.fleet.drill_reports._finished.add(
                app.state.fleet.missions["cerber"]
            )
            frame, _ = until(ws, "stopped", limit=12)
            assert frame["reason"] == "exercise_finished"
            stopped = client.get(base + "/state").json()
            assert not stopped["path"] and stopped["v"] == 0
            assert client.post(base + "/goto", json={"x": 4, "y": 1}).status_code == 409
            for msg in (
                {"t": "goto", "x": 4, "y": 3},
                {"t": "teleport", "x": 4, "y": 1},
                {"t": "scale", "value": 8},
            ):
                ws.send_json(msg)
                frame, _ = until(ws, "rejected", limit=12)
                assert frame["reason"] == "exercise_finished"
            assert client.post(base + "/stop").json()["reason"] == "exercise_finished"
            assert client.get(base + "/state").json()["pose"] == stopped["pose"]


def test_opted_in_questions_use_one_generic_gemini_request_and_store_sources(
    tmp_path, monkeypatch
):
    from medbot import fleet_drill_questions

    requests = []
    wording = {
        "check_in": "How are you doing at the moment?",
        "help": "Would you like someone from the team to come over?",
        "message": "Is there a message I can pass to the medic?",
    }

    async def gemini(payload):
        requests.append(payload)
        return json.dumps(wording)

    monkeypatch.setattr(fleet_drill_questions.partners, "_gemini_json", gemini)
    save_site(tmp_path, "reference", house())
    app = gateway(tmp_path, SimulatedLink())
    url = "/api/fleet/cerber/encounters"
    with TestClient(app, base_url=BASE) as client:
        app.state.test_medic.login(client)
        app.state.test_medic.connect(client, "cerber")
        actor = next(a for a in client.get(url).json()["people"] if a["nearby"])
        ask = url + "/" + actor["id"] + "/ask"
        for topic, question in wording.items():
            result = client.post(
                ask, json={"topic": topic, "gemini_questions": True}
            ).json()
            assert result["turn"]["question"] == question
            assert result["turn"]["question_source"] == "gemini"
            assert (
                result["turn"]["question_model"]
                == fleet_drill_questions.partners.GEMINI_MODEL
            )
        assert len(requests) == 1
        prompt = json.dumps(requests[0])
        assert not any(
            x in prompt
            for x in [
                actor["name"],
                actor["id"],
                str(actor["x"]),
                "Tempelhofer",
                result["turn"]["answer"],
            ]
        )
        # An already-delivered question is immutable, including its origin.
        assert client.post(ask, json={"topic": "message"}).json() == result
    with sqlite3.connect(tmp_path / "events.sqlite") as db:
        sources = [
            r[0]
            for r in db.execute(
                "SELECT json_extract(turn,'$.question_source') FROM exercise_dialogue"
            )
        ]
        assert sources == ["gemini"] * 3


def test_invalid_or_offline_wording_uses_a_recorded_scripted_fallback(
    tmp_path, monkeypatch
):
    from medbot import fleet_drill_questions

    async def invalid(payload):
        # Valid JSON, but not an appropriate question about this exercise.
        return json.dumps(
            fleet_drill_questions.SCRIPTED
            | {"check_in": "What is your complete date of birth?"}
        )

    monkeypatch.setattr(fleet_drill_questions.partners, "_gemini_json", invalid)
    save_site(tmp_path, "reference", house())
    app = gateway(tmp_path, SimulatedLink())
    url = "/api/fleet/cerber/encounters"
    with TestClient(app, base_url=BASE) as client:
        app.state.test_medic.login(client)
        app.state.test_medic.connect(client, "cerber")
        actor = next(a for a in client.get(url).json()["people"] if a["nearby"])
        ask = url + "/" + actor["id"] + "/ask"
        for topic in ("check_in", "help"):
            turn = client.post(
                ask, json={"topic": topic, "gemini_questions": True}
            ).json()["turn"]
            assert turn["question_source"] == "scripted_fallback"
            assert turn["question"] == fleet_drill_questions.SCRIPTED[topic]
            assert "question_model" not in turn


def test_releasing_grant_while_gemini_phrases_questions_prevents_a_saved_turn(
    tmp_path, monkeypatch
):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from medbot import fleet_drill_questions

    entered, release = Event(), Event()

    async def delayed():
        entered.set()
        assert await asyncio.to_thread(release.wait, 3)
        return dict(fleet_drill_questions.SCRIPTED)

    monkeypatch.setattr(fleet_drill_questions, "generate_questions", delayed)
    save_site(tmp_path, "reference", house())
    app = gateway(tmp_path, SimulatedLink())
    url = "/api/fleet/cerber/encounters"
    with (
        TestClient(app, base_url=BASE) as client,
        ThreadPoolExecutor(max_workers=1) as worker,
    ):
        app.state.test_medic.login(client)
        app.state.test_medic.connect(client, "cerber")
        actor = next(a for a in client.get(url).json()["people"] if a["nearby"])
        ask = url + "/" + actor["id"] + "/ask"
        pending = worker.submit(
            client.post, ask, json={"topic": "check_in", "gemini_questions": True}
        )
        try:
            assert entered.wait(3)
            assert client.post("/api/auth/robots/cerber/disconnect").status_code == 200
        finally:
            release.set()
        assert pending.result().status_code == 403
        assert not app.state.fleet.encounters.evidence("cerber")
