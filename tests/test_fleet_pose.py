"""The sidecar may write fresh local measurements, never read or command a robot."""

import json
import secrets
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from medbot.fleet_events import FleetRecorder
from medbot.fleet_pose import MAX_BODY_BYTES, POSE_PATH, mount_station_pose


def sample(mission, *, age=0):
    return {
        "mission_id": mission,
        "frame": "gateway",
        "measured_at": (datetime.now(UTC) - timedelta(seconds=age)).isoformat(),
        "x": 1,
        "y": -2.25,
        "z": 0.45,
    }


@pytest.fixture
def station_env(tmp_path, monkeypatch):
    token = secrets.token_urlsafe(32)
    mission = secrets.token_hex(16)
    monkeypatch.setenv("MEDBOT_STATION_POSE_TOKEN", token)

    def make(retain=False):
        recorder = FleetRecorder(tmp_path / "station.sqlite", record_position=retain)
        fake_fleet = SimpleNamespace(
            recorder=recorder,
            missions={"cerber": mission},
            trusted=lambda h: h.get("host") == "localhost",
        )
        app = FastAPI()
        return app, recorder, mount_station_pose(app, fake_fleet)

    return make, mission, {"authorization": f"Bearer {token}"}


@pytest.mark.parametrize("retain", [False, True])
async def test_accepted_pose_keeps_source_and_honors_persistence_setting(
    station_env, retain
):
    make, mission, headers = station_env
    app, recorder, station = make(retain)
    await recorder.start()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            body = sample(mission, age=0.25)
            r = await client.post(POSE_PATH, headers=headers, json=body)
            assert r.status_code == 202 and r.json() == {"status": "accepted"}
            current = station.current()
            assert current["measured_at"] == body["measured_at"]
            assert datetime.fromisoformat(
                current["received_at"]
            ) > datetime.fromisoformat(current["measured_at"])
            assert (current["x"], current["y"], current["z"]) == (1.0, -2.25, 0.45)
            assert (
                await client.post(POSE_PATH, headers=headers, json=body)
            ).status_code == 409
            assert (
                await client.post(
                    POSE_PATH, headers=headers, json=sample(mission, age=1)
                )
            ).status_code == 409
            assert (await client.get(POSE_PATH, headers=headers)).status_code == 405
        entries = await recorder.timeline(mission)
        assert len(entries) == 1
        row = entries[0]
        assert row["source"] == "station_pose" and row["kind"] == "position_observed"
        assert row["duration_ms"] >= 250
        assert (row["x"], row["y"], row["z"]) == (
            (1.0, -2.25, 0.45) if retain else (None, None, None)
        )
    finally:
        await recorder.stop()


async def test_rejects_untrusted_writer_wrong_scope_and_invalid_measurements(
    station_env,
):
    make, mission, headers = station_env
    app, recorder, station = make()
    remote = httpx.ASGITransport(app=app, client=("192.0.2.3", 58120))
    async with httpx.AsyncClient(
        transport=remote, base_url="http://localhost"
    ) as remote_client:
        assert (
            await remote_client.post(POSE_PATH, headers=headers, json=sample(mission))
        ).status_code == 403
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        valid = sample(mission)
        assert (await client.post(POSE_PATH, json=valid)).status_code == 401
        assert (
            await client.post(
                POSE_PATH, headers={**headers, "origin": "http://localhost"}, json=valid
            )
        ).status_code == 403
        assert (
            await client.post(
                POSE_PATH, headers={**headers, "host": "other.invalid"}, json=valid
            )
        ).status_code == 403
        assert (
            await client.post(POSE_PATH, headers=headers, json=sample("other"))
        ).status_code == 409
        for bad in (
            sample(mission, age=6),
            sample(mission, age=-3),
            {**valid, "frame": "robot"},
            {**valid, "x": False},
            {**valid, "y": "1"},
            {**valid, "z": 10_001},
            {**valid, "measured_at": "2026-11-28"},
            {**valid, "extra": True},
        ):
            assert (
                await client.post(POSE_PATH, headers=headers, json=bad)
            ).status_code == 422
        data_headers = {**headers, "Content-Type": "application/json"}
        nonfinite = json.dumps({**valid, "x": float("nan")})
        assert (
            await client.post(POSE_PATH, headers=data_headers, content=nonfinite)
        ).status_code == 422
        assert (
            await client.post(
                POSE_PATH, headers=data_headers, content=b" " * (MAX_BODY_BYTES + 1)
            )
        ).status_code == 413
        assert (
            await client.post(POSE_PATH, headers=headers, content="x")
        ).status_code == 415
        assert (
            await client.post(POSE_PATH, headers=headers, json=valid)
        ).status_code == 503  # recorder is down
    assert station.current() is None and await recorder.timeline(mission) == []


async def test_unconfigured_station_is_disabled(station_env, monkeypatch):
    make, mission, headers = station_env
    monkeypatch.setenv("MEDBOT_STATION_POSE_TOKEN", "short")
    app, _, _ = make()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        assert (
            await client.post(POSE_PATH, headers=headers, json=sample(mission))
        ).status_code == 503


async def test_station_gps_is_authenticated_mission_scoped_and_expires(station_env):
    from medbot.fleet_pose import GPS_FRESH_SECONDS, GPS_PATH
    from medbot.fleet_sites import DELTA, SITES

    make, mission, headers = station_env
    app, _, station = make()
    fix = {
        "mission_id": mission,
        "measured_at": datetime.now(UTC).isoformat(),
        "latitude": 52.524123,
        "longitude": 13.374321,
        "accuracy_m": 8.5,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        assert (await client.post(GPS_PATH, json=fix)).status_code == 401
        assert (
            await client.post(GPS_PATH, headers=headers, json={**fix, "longitude": 181})
        ).status_code == 422
        assert (
            await client.post(
                GPS_PATH, headers=headers, json={**fix, "mission_id": "previous"}
            )
        ).status_code == 409
        assert (
            await client.post(GPS_PATH, headers=headers, json=fix)
        ).status_code == 202
        assert (
            await client.post(GPS_PATH, headers=headers, json=fix)
        ).status_code == 409
    primary = SITES["cerber"]
    assert station.gps_context(primary)["origin"] == "station_gps"
    assert station.gps_context(primary)["latitude"] == 52.524
    assert station.gps_context(primary, for_lookup=True)["latitude"] == fix["latitude"]
    assert station.gps_context(SITES["cerber-02"])["origin"] == "assigned_pin"
    station._gps["time"] -= timedelta(seconds=GPS_FRESH_SECONDS + 1)
    assert station.gps_context(primary)["origin"] == "unknown"
    assert station.gps_context(primary)["latitude"] is None
    assert station.gps_context(primary)["fix_stale"]

    station.simulation_place = DELTA
    assert station.gps_context(primary)["origin"] == "simulation_pin"
    station._gps["time"] += timedelta(seconds=GPS_FRESH_SECONDS + 1)
    assert station.gps_context(primary)["origin"] == "station_gps"
