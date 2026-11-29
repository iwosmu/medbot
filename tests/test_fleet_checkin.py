"""The station simulator checks in with a reported fictional participant."""

import io
import wave
from types import SimpleNamespace

from fastapi.testclient import TestClient

from medbot import fleet_checkin, fleet_partners as partners
from medbot.app import create_app
from medbot.fleet_events import FleetRecorder
from medbot.fleet_sites import SimulatedLink


def test_simulated_check_in_requires_a_nearby_reported_contact_and_uses_heard_audio(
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
