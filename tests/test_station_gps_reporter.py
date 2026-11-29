"""A consented station sample crosses the existing write-only receiver boundary."""

import runpy
import secrets
from datetime import UTC, datetime
from pathlib import Path

import httpx

from medbot.fleet_pose import GPS_PATH, StationPose
from medbot.fleet_sites import SITES

reporter = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts/share_station_gps.py")
)["reporter"]


async def test_station_reporter_only_submits_one_explicit_same_origin_fix():
    from fastapi import FastAPI

    class Fleet:
        def __init__(self):
            self.missions = {"cerber": "my-mission"}

        @staticmethod
        def trusted(headers):
            return headers["host"] == "127.0.0.1:8000"

    token = secrets.token_urlsafe(32)
    station = StationPose(Fleet(), token)
    gateway = FastAPI()
    gateway.post(GPS_PATH, status_code=202)(station.receive_gps)
    station_origin = "http://127.0.0.1:42679"
    nonce = secrets.token_urlsafe(32)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=gateway), base_url="http://127.0.0.1:8000"
    ) as gateway_client:
        app = reporter("my-mission", token, station_origin, nonce, gateway_client)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=station_origin
        ) as browser:
            page = await browser.get("/")
            assert page.is_success and token not in page.text and nonce not in page.text
            assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
            assert (await browser.get("/capture.js")).is_success
            assert (
                await browser.get("/", headers={"host": "elsewhere.example"})
            ).status_code == 403
            fix = {
                "latitude": 52.4799,
                "longitude": 13.4394,
                "accuracy_m": 9,
                "measured_at": datetime.now(UTC).isoformat(),
            }
            headers = {"origin": station_origin, "x-station-request": nonce}
            for change in (
                {"origin": "https://unrelated.example"},
                {"x-station-request": "wrong"},
            ):
                assert (
                    await browser.post("/fix", headers={**headers, **change}, json=fix)
                ).status_code == 403
            assert station.gps_context(SITES["cerber"])["origin"] == "unknown"
            assert (
                await browser.post(
                    "/fix", headers=headers, json={**fix, "mission_id": "other"}
                )
            ).status_code == 422
            assert (
                await browser.post(
                    "/fix", headers=headers, json={**fix, "longitude": 200}
                )
            ).status_code == 422
            assert (await browser.post("/fix", headers=headers, json=fix)).is_success
            assert (
                await browser.post("/fix", headers=headers, json=fix)
            ).status_code == 409
            assert station.gps_context(SITES["cerber"])["origin"] == "station_gps"
            assert station.gps_context(SITES["cerber"])["accuracy_m"] == 9
