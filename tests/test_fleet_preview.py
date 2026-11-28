"""Smoke the actual rehearsal entry point without opening a network listener."""

import os
import re
import runpy
import secrets
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import pytest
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


@pytest.fixture
def mac_key_prompt(monkeypatch):
    preview = runpy.run_path(str(PREVIEW))
    browser, prompt, clipboard = Mock(), Mock(return_value=""), Mock()
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("webbrowser.open_new_tab", browser)
    monkeypatch.setattr("getpass.getpass", prompt)
    monkeypatch.setattr("subprocess.run", clipboard)
    return preview, browser, prompt, clipboard


@pytest.mark.parametrize("typed", [False, True], ids=["clipboard", "manual"])
def test_mac_sms_setup_with_saved_secret(mac_key_prompt, tmp_path, capsys, typed):
    preview, browser, prompt, clipboard = mac_key_prompt
    account = preview["sms_account"]
    key = "manual-account-key" if typed else secrets.token_hex(4)
    secret = secrets.token_urlsafe(18)
    settings = tmp_path / ".env"
    contents = f"MEDBOT_MEDIC_PHONE=+12025550142\nVONAGE_API_SECRET={secret}\n"
    settings.write_text(contents)
    prompt.return_value = key if typed else ""
    clipboard.return_value.stdout = (key + "\n").encode()
    provider = Mock()
    with (
        patch.dict(os.environ, {}, clear=True),
        patch.dict(account.__globals__, VonageVerify=provider),
    ):
        auth, _ = account(settings)
        assert auth.configured and "VONAGE_API_KEY" not in os.environ
    provider.assert_called_once_with(key, secret)
    browser.assert_called_once()
    url = urlsplit(browser.call_args.args[0])
    assert url.scheme == "https" and url.hostname in {
        "dashboard.vonage.com",
        "dashboard.nexmo.com",
    }
    prompt.assert_called_once()
    if typed:
        clipboard.assert_not_called()
    else:
        clipboard.assert_called_once_with(
            ["/usr/bin/pbpaste"], capture_output=True, check=True, timeout=3
        )
    assert settings.read_text() == contents
    output = capsys.readouterr()
    visible = output.out + output.err + str(prompt.call_args) + url.geturl()
    assert key not in visible and secret not in visible


@pytest.mark.parametrize(
    "clipboard_value", ["clipboard note", "abcd\nefab", "saved secret"]
)
def test_mac_sms_setup_rejects_and_redacts_clipboard(
    mac_key_prompt, capsys, clipboard_value
):
    preview, _, _, clipboard = mac_key_prompt
    secret = secrets.token_hex(4)
    candidate = secret if clipboard_value == "saved secret" else clipboard_value
    clipboard.return_value.stdout = candidate.encode()
    with pytest.raises(SystemExit) as error:
        preview["mac_dashboard_key"](secret)
    output = capsys.readouterr()
    visible = output.out + output.err + str(error.value)
    assert candidate not in visible and secret not in visible
