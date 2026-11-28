import os
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from medbot import fleet_media


# Container signature fixture for the HTTP/storage contract. No hardware or decoder is used.
BODY = b"\x1a\x45\xdf\xa3\x87\x42\x82\x84webm" + b"drill-stream" * 10
HEADERS = {"content-type": "video/webm", "x-grant": "session-A"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDBOT_CLIPS_DIR", str(tmp_path / "media"))
    events = []
    live = {"token": "session-A"}

    def grant(request, robot_id):
        if robot_id == "cerber" and request.headers.get("x-grant") == "session-A":
            return live["token"]

    def require(request, robot_id):
        if not grant(request, robot_id):
            raise HTTPException(403, "Robot grant required")

    fleet = SimpleNamespace(
        auth=SimpleNamespace(robot_grant=grant),
        require_robot=require,
        emit=lambda robot, kind, **fields: events.append((robot, kind, fields)),
    )
    app = FastAPI()
    fleet_media.mount_clips(app, fleet)
    return (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ),
        events,
        live,
    )


async def test_scoped_clip_storage_playback_and_expiry(setup, tmp_path):
    client, events, _ = setup
    async with client:
        route = "/api/fleet/cerber/clips"
        assert (
            await client.post(route, headers=HEADERS, content=BODY)
        ).status_code == 400
        saved = await client.post(
            route + "?consent=true&width=640&height=360&duration_ms=2000",
            headers=HEADERS,
            content=BODY,
        )
        assert saved.status_code == 201
        result = saved.json()
        assert events == [
            (
                "cerber",
                "camera_clip_saved",
                {
                    "correlation_id": result["clip_id"],
                    "width": 640,
                    "height": 360,
                    "duration_ms": 2000,
                    "frame_count": None,
                },
            )
        ]
        assert result["bytes"] == len(BODY)
        file = tmp_path / "media" / "cerber" / f"{result['clip_id']}.webm"
        assert file.stat().st_mode & 0o077 == 0
        assert (await client.get(route, headers=HEADERS)).json()["clips"][0][
            "clip_id"
        ] == result["clip_id"]
        assert (await client.get(result["url"])).status_code == 403
        assert (
            await client.get(result["url"].replace("cerber", "other"), headers=HEADERS)
        ).status_code == 403
        part = await client.get(
            result["url"], headers={**HEADERS, "Range": "bytes=4-9"}
        )
        assert part.status_code == 206 and part.content == BODY[4:10]
        assert part.headers["cache-control"] == "private, no-store"
        old = time.time() - fleet_media.TTL_SECONDS - 5
        os.utime(file, (old, old))
        assert (await client.get(result["url"], headers=HEADERS)).status_code == 404
        assert (await client.get(route, headers=HEADERS)).json() == {"clips": []}
        assert not file.exists()


async def test_invalid_upload_or_revoked_grant_leaves_no_media(
    setup, tmp_path, monkeypatch
):
    client, events, live = setup
    path = "/api/fleet/cerber/clips?consent=true"
    async with client:
        resp = await client.post(path, headers=HEADERS, content=b"invalid data")
        assert resp.status_code == 415
        monkeypatch.setattr(fleet_media, "MAX_BYTES", len(BODY))

        async def oversize():
            yield BODY
            yield b"x"

        assert (
            await client.post(path, headers=HEADERS, content=oversize())
        ).status_code == 413

        async def revoked():
            yield BODY[:14]
            live["token"] = "replacement"
            yield BODY[14:]

        assert (
            await client.post(path, headers=HEADERS, content=revoked())
        ).status_code == 403
        initial = (await client.get(path.split("?")[0], headers=HEADERS)).headers[
            "x-medbot-clip-grant"
        ]
        live["token"] = "third-grant"
        sent = await client.post(
            path, headers={**HEADERS, "x-medbot-clip-grant": initial}, content=BODY
        )
        assert sent.status_code == 403
        assert events == [] and not list((tmp_path / "media/cerber").iterdir())


async def test_camera_metrics_require_robot_access_and_report_receiver_observations(
    setup,
):
    client, events, _ = setup
    async with client:
        endpoint = "/api/fleet/cerber/camera/metrics"
        data = {"width": 640, "height": 360, "duration_ms": 4005, "frame_count": 95}
        assert (await client.post(endpoint, json=data)).status_code == 403
        assert (
            await client.post(endpoint, headers={"x-grant": "session-A"}, json=data)
        ).status_code == 204
        assert events == [
            ("cerber", "camera_stream_sample", {"source": "operator_browser", **data})
        ]
        assert (
            await client.post(endpoint, headers={"x-grant": "session-A"}, json=data)
        ).status_code == 429
