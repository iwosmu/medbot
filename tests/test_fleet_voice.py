"""Voice interpretation can suggest only actions available to the current drill role."""

import json

import pytest
from fastapi.testclient import TestClient

from medbot import fleet_partners as partners
from medbot.app import create_app
from medbot.fleet_events import FleetRecorder
from medbot.fleet_sites import SimulatedLink


def test_voice_interprets_workspace_and_verified_simulation_without_acting(
    enrolled_medic, tmp_path, monkeypatch
):
    app = create_app(
        SimulatedLink(),
        "",
        8000,
        spawn_video=False,
        auth=enrolled_medic.auth,
        recorder=FleetRecorder(tmp_path / "events.sqlite3"),
    )
    calls = []
    answer = "tab:events"
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-value")

    async def exchange(_service, _url, _headers, payload):
        data = json.loads(payload["contents"][0]["parts"][0]["text"])
        calls.append(data)
        return {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": json.dumps(answer)}]},
                }
            ]
        }

    monkeypatch.setattr(partners, "_post_json", exchange)
    base = "/api/fleet/cerber-02/voice/intent"
    turn = {
        "role": "Medic",
        "text": "Bring up the mission records please",
        "drill_consent": True,
    }
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.post(base, json=turn).status_code == 401
        enrolled_medic.login(client)
        assert client.get(base.replace("/intent", "/access")).status_code == 403
        assert (
            client.post(base, json=turn | {"drill_consent": False}).status_code == 400
        )
        assert client.post(base, json=turn | {"role": "Volunteer"}).status_code == 403
        assert not calls
        assert client.post(base, json=turn).json() == {"intent": "tab:events"}
        assert not {"interview","approach","tab:encounter","question:help"} & calls[-1]["choices"].keys()
        assert not any(k.startswith("motion:") for k in calls[-1]["choices"])
        assert "site:cerber-03" in calls[-1]["choices"]
        enrolled_medic.connect(client, "cerber-02")
        access = base.replace("/intent", "/access")
        initial = client.get(access).json()["context"]
        answer = "motion:right"
        proposal = client.post(
            base,
            json=turn | {"role": "Volunteer", "text": "Would you slide to my right?"},
        )
        assert proposal.json() == {"intent": "motion:right"}
        assert (
            "motion:right" in calls[-1]["choices"]
            and "tab:events" not in calls[-1]["choices"]
        )
        assert app.state.fleet.drivers["cerber-02"].link.pose() == (0, 0, 0)
        answer = "dispatch"
        assert client.post(base, json=turn).status_code == 502
        assert client.post("/api/auth/robots/cerber-02/disconnect").is_success
        assert client.get(access).status_code == 403
        enrolled_medic.connect(client, "cerber-02")
        assert client.get(access).json()["context"] != initial
        app.state.fleet.drill_reports._finished.add(app.state.fleet.missions["cerber-02"])
        assert client.get(access).status_code == 409
        assert client.post(base, json=turn | {"role": "Volunteer"}).status_code == 403


@pytest.mark.parametrize(
    "scope,expected", [("workspace-transcribe", 200), ("transcribe", 403)]
)
def test_workspace_microphone_needs_session_and_consent_without_robot_access(
    enrolled_medic, tmp_path, monkeypatch, scope, expected
):
    app = create_app(
        SimulatedLink(),
        "",
        8000,
        spawn_video=False,
        auth=enrolled_medic.auth,
        recorder=FleetRecorder(tmp_path / "events.sqlite3"),
    )
    calls = []

    async def transcribe(audio):
        calls.append(audio)
        return "go to the activity timeline"

    monkeypatch.setattr(partners, "transcribe_drill", transcribe)
    base = f"/api/fleet/cerber-02/voice/{scope}"
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.post(base, content=b"fake").status_code == 401
        enrolled_medic.login(client)
        assert client.post(base, content=b"fake").status_code in {400, 403}
        assert not calls
        audio = bytes(96_000)  # Two seconds of 24 kHz mono PCM exceeds the generic HTTP body limit.
        response = client.post(base + "?drill_consent=true", content=audio)
        assert response.status_code == expected
        assert calls == ([audio] if expected == 200 else [])


def test_simulated_check_in_requires_a_nearby_reported_contact_and_uses_heard_audio(
    enrolled_medic, tmp_path, monkeypatch
):
    import io
    import wave
    from types import SimpleNamespace

    from medbot import fleet_checkin

    app = create_app(
        SimulatedLink(),
        "",
        8000,
        spawn_video=False,
        auth=enrolled_medic.auth,
        recorder=FleetRecorder(tmp_path / "events.sqlite3"),
    )
    response_path = "/api/fleet/cerber/voice/simulated-check-in"
    query = {"drill_consent": "true", "incident_id": "tag1"}
    emitted = []
    monkeypatch.setattr(
        app.state.fleet,
        "emit",
        lambda robot, kind, **fields: emitted.append((kind, fields)),
    )
    wav_out = io.BytesIO()
    with wave.open(wav_out, "wb") as wav:
        wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00" * 4800)

    async def opening(seen):
        assert seen == 3
        return {"model": "test-model", "question": fleet_checkin.OPENINGS[0]}

    async def speak(words):
        assert words in (fleet_checkin.PARTICIPANT, fleet_checkin.OPENINGS[0])
        return wav_out.getvalue()

    async def transcribe(pcm):
        assert pcm == b"\x00\x00" * 2400
        return "I can hear you."

    monkeypatch.setattr(fleet_checkin, "_opening", opening)
    monkeypatch.setattr(partners, "speak_drill", speak)
    monkeypatch.setattr(partners, "transcribe_drill", transcribe)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.post(response_path, params=query).status_code == 401
        enrolled_medic.login(client)
        assert client.post(response_path, params=query).status_code == 403
        enrolled_medic.connect(client, "cerber")
        assert (
            client.post(
                response_path, params=query | {"drill_consent": False}
            ).status_code
            == 400
        )
        assert client.post(response_path, params=query).status_code == 409
        twin = app.state.twin_hub.twin
        contact = {"x": twin.pose.x + 6, "y": twin.pose.y, "seen": 3}
        # Active simulation's reporter, independent of whether this test installed a particular map.
        monkeypatch.setattr(
            twin,
            "search",
            SimpleNamespace(
                active=False,
                report=lambda: {"find": contact, "reported": {"id": "tag1"}},
            ),
        )
        assert client.post(response_path, params=query).status_code == 409
        contact["x"] = twin.pose.x
        assert (
            client.post(
                response_path, params=query | {"incident_id": "other"}
            ).status_code
            == 409
        )
        result = client.post(response_path, params=query)
        assert (
            result.is_success
            and result.json()["participant_reply"] == "I can hear you."
        )
        assert [
            kind
            for kind, fields in emitted
            if fields.get("source") == "simulated_checkin"
        ] == ["voice_output", "voice_input", "exercise_dialogue"]
        monkeypatch.setattr(twin, "search", None)
