"""The media relay is private even when reached on loopback outside the ASGI proxy."""

import base64
from hashlib import sha256
from unittest.mock import Mock

import httpx
import pytest

from medbot import video


@pytest.fixture
def launch(monkeypatch, tmp_path):
    binary = tmp_path / "mediamtx"
    binary.touch()
    monkeypatch.setattr(video, "MEDIAMTX", binary)
    process = Mock()
    process.poll.return_value = None
    popen = Mock(return_value=process)
    monkeypatch.setattr(video.subprocess, "Popen", popen)
    monkeypatch.setenv("VONAGE_API_SECRET", "parent-only")
    monkeypatch.setenv("MTX_AUTHMETHOD", "jwt")
    return popen


def test_default_config_grants_no_direct_media_read_or_control():
    config = video.MEDIAMTX_CONFIG.read_text().splitlines()
    assert "authMethod: internal" in config
    assert "authInternalUsers: []" in config
    assert "webrtcAddress: 127.0.0.1:8889" in config
    assert "apiAddress: 127.0.0.1:9997" in config
    assert "rtspAddress: 127.0.0.1:8554" in config


@pytest.mark.parametrize(
    "source, path",
    [("rtsp://robot.invalid:8554/test", "cam"), ("rtsp://127.0.0.1:8554/fake", "fake")],
)
async def test_gateway_authenticates_to_relay_with_an_isolated_process_identity(
    launch, source, path
):
    consumed = []

    async def upstream(req):
        consumed.append(req)
        if req.url.port == 9997:
            return httpx.Response(200, json={"ready": True, "readers": []})
        return httpx.Response(
            201, headers={"Location": f"/{path}/whep/demo"}, content=b"answer"
        )

    camera = video.Video(source, transport=httpx.MockTransport(upstream))
    camera.start()
    args = launch.call_args
    environment = args.kwargs["env"]
    try:
        assert environment["MTX_PATHS_CAM_SOURCE"] == source
        assert (
            "VONAGE_API_SECRET" not in environment
            and "MTX_AUTHMETHOD" not in environment
        )
        prefix = "MTX_AUTHINTERNALUSERS_0_"
        assert environment[prefix + "PERMISSIONS_0_ACTION"] == "read"
        assert environment[prefix + "PERMISSIONS_0_PATH"] == path
        assert environment[prefix + "PERMISSIONS_1_ACTION"] == "api"
        assert environment[prefix + "IPS"] == "127.0.0.1,::1"
        if path == "fake":
            assert environment["MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_PATH"] == "fake"
            assert (
                environment["MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_ACTION"] == "publish"
            )
            assert {
                k
                for k in environment
                if k.startswith("MTX_AUTHINTERNALUSERS_1_PERMISSIONS")
            } == {
                "MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_ACTION",
                "MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_PATH",
            }
        else:
            assert "any" not in environment.values()
        assert (await camera.status())["streaming"] is True
        assert (
            await camera.whep(
                "POST",
                None,
                b"offer",
                {"Authorization": "Bearer browser", "Cookie": "unused"},
            )
        ).content == b"answer"
        assert [req.url.path for req in consumed] == [
            f"/v3/paths/get/{path}",
            f"/{path}/whep",
        ]
        for req in consumed:
            assert req.url.host == "127.0.0.1" and "cookie" not in req.headers
            scheme, credentials = req.headers["authorization"].split()
            user, password = base64.b64decode(credentials).split(b":", 1)
            assert scheme == "Basic" and user.decode() == environment[prefix + "USER"]
            expected = "sha256:" + base64.b64encode(sha256(password).digest()).decode()
            assert environment[prefix + "PASS"] == expected
            assert password.decode() not in environment.values()
        old_hash = environment[prefix + "PASS"]
        another = video.Video(source)
        another.start()
        assert launch.call_args.kwargs["env"][prefix + "PASS"] != old_hash
        await another.close()
    finally:
        await camera.close()


async def test_disabled_relay_never_adopts_an_external_server():
    camera = video.Video(
        "rtsp://robot.invalid/test",
        transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request")),
    )
    try:
        assert not (await camera.status())["ok"]
        with pytest.raises(RuntimeError):
            await camera.whep("POST", None, b"offer", {})
    finally:
        await camera.close()
