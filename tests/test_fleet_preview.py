"""Smoke the actual rehearsal entry point without opening a network listener."""

import os
import re
import runpy
import secrets
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from medbot.fleet_auth import COOKIE
from medbot.fleet_sites import SimulatedLink

PREVIEW = Path(__file__).resolve().parents[1] / "scripts/preview_fleet.py"


def test_preview_gates_two_robots_with_terminal_codes_and_isolates_live_state(
    tmp_path, capsys
):
    preview = runpy.run_path(str(PREVIEW))
    password = secrets.token_urlsafe(16)
    sentinel = {
        "VONAGE_API_KEY": "unused",
        "CLICKHOUSE_URL": "unused",
        "GEMINI_API_KEY": "unused",
        "TAVILY_API_KEY": "unused",
        "GRADIUM_API_KEY": "unused",
        "MEDBOT_CLIPS_DIR": "unused",
    }

    def next_code():
        match = re.search(
            r"^New preview verification code: (\d{6})$",
            capsys.readouterr().out,
            re.MULTILINE,
        )
        assert match
        return {"code": match[1]}

    # The real launcher owns its process environment. Restore the runner's environment here.
    with patch.dict(os.environ, sentinel):
        app = preview["preview_app"](tmp_path, password, 18057)
        assert sentinel.keys().isdisjoint(os.environ)
        assert isinstance(app.state.driver.link, SimulatedLink)
        with TestClient(app, base_url="http://127.0.0.1:18057") as client:
            page = client.get("/login")
            assert "Local preview" in page.text and password not in page.text
            assert client.get("/api/fleet").status_code == 401
            assert client.post(
                "/api/auth/login", json={"username": "medic", "password": password}
            ).is_success
            assert client.post("/api/auth/login/verify", json=next_code()).is_success
            assert client.cookies.get(
                "medbot_preview_session"
            ) and not client.cookies.get(COOKIE)
            assert len(client.get("/api/fleet").json()["sites"]) == 3
            assert client.get("/console").status_code == 403
            for robot in ["cerber-02", "cerber"]:
                target = f"/api/auth/robots/{robot}"
                assert client.post(target + "/challenge").is_success
                assert client.post(target + "/verify", json=next_code()).is_success
                assert client.get("/api/auth/status").json()["robot_id"] == robot
            assert client.get("/console").status_code == 200
            assert client.post("/api/fleet/cerber/research").status_code == 503
            assert client.post("/api/auth/logout").is_success
            assert not client.cookies.get("medbot_preview_session")


def test_busy_preview_port_gets_a_fresh_loopback_listener(monkeypatch):
    import errno
    import socket

    preview = runpy.run_path(str(PREVIEW))
    attempts = []
    reserved = object()

    def reserve(address):
        attempts.append(address)
        if address[1] != 0:
            raise OSError(errno.EADDRINUSE, "in use")
        return reserved

    monkeypatch.setattr(socket, "create_server", reserve)
    assert preview["open_listener"]() is reserved
    assert attempts == [("127.0.0.1", preview["PREFERRED_PORT"]), ("127.0.0.1", 0)]


def test_sms_mode_uses_verify_after_password_and_again_for_selected_robot(
    tmp_path, monkeypatch, capsys
):
    import getpass
    import json
    import sys
    from uuid import uuid4

    import httpx

    from medbot.fleet_auth import VonageVerify

    preview = runpy.run_path(str(PREVIEW))
    credentials = [secrets.token_hex(4), secrets.token_urlsafe()]
    prompts = []

    def answer(prompt):
        prompts.append(prompt)
        return credentials[len(prompts) - 1]

    monkeypatch.setattr(getpass, "getpass", answer)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    calls = []
    issued = {}

    def verify_service(request):
        payload = json.loads(request.content)
        calls.append(request.url.path)
        if request.url.path == "/v2/verify":
            assert payload["workflow"] == [{"channel": "sms", "to": "12025550142"}]
            request_id = str(uuid4())
            issued[request_id] = f"{secrets.randbelow(1_000_000):06d}"
            return httpx.Response(202, json={"request_id": request_id})
        request_id = request.url.path.rsplit("/", 1)[-1]
        assert payload["code"] == issued[request_id]
        return httpx.Response(
            200, json={"request_id": request_id, "status": "completed"}
        )

    def provider(key, secret):
        assert [key, secret] == credentials
        return VonageVerify(key, secret, transport=httpx.MockTransport(verify_service))

    account = preview["sms_account"]
    monkeypatch.setitem(account.__globals__, "VonageVerify", provider)
    with patch.dict(os.environ, {}, clear=True):
        settings = tmp_path / ".env"
        settings.write_text(
            "VONAGE_API_KEY=a-saved-value\nMEDBOT_MEDIC_PHONE=+12025550142\n"
        )
        auth, first_factor = account(settings)
        assert auth.configured and first_factor
        assert len(prompts) == 2 and all("a-saved-value" not in p for p in prompts)
        app = preview["preview_app"](tmp_path, first_factor, 18058, sms_auth=auth)
        with TestClient(app, base_url="http://127.0.0.1:18058") as client:
            assert "real verification codes by SMS" in client.get("/login").text
            login = {"username": "medic", "password": "incorrect"}
            assert client.post("/api/auth/login", json=login).status_code == 401
            assert not calls
            login["password"] = first_factor
            assert client.post("/api/auth/login", json=login).is_success
            assert client.post(
                "/api/auth/login/verify", json={"code": list(issued.values())[-1]}
            ).is_success
            assert client.cookies.get("medbot_sms_demo_session")
            robot = "/api/auth/robots/cerber-02"
            assert client.post(robot + "/challenge").is_success
            assert client.post(
                robot + "/verify", json={"code": list(issued.values())[-1]}
            ).is_success
            assert client.get("/api/auth/status").json()["robot_id"] == "cerber-02"
    assert len(issued) == 2 and len(calls) == 4
    output = capsys.readouterr().out
    assert all(value not in output for value in [*issued.values(), *credentials])
