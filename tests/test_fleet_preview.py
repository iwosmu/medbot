"""Smoke the actual rehearsal entry point without opening a network listener."""

import json
import os
import re
import runpy
import secrets
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from medbot.fleet_auth import COOKIE, GRANT_SECONDS, SESSION_SECONDS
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
        now = [0]
        app.state.fleet.auth._clock = lambda: now[0]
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
                "medbot_preview_18057_session"
            ) and not client.cookies.get(COOKIE)
            sites = client.get("/api/fleet").json()["sites"]
            assert len(sites) == 3
            primary = next(site for site in sites if site["robot_id"] == "cerber")
            assert primary["planning_map_name"] == client.get("/api/map").json()["map"]["name"] == "demo-floor"
            assert primary["planning_map_label"] == client.get("/api/map").json()["map"]["display_name"] == "The Delta Campuss"
            assert primary["latitude"] is None and primary["visitor_url"] is None
            assert primary["location_context"]["origin"] == "simulation_pin"
            assert client.get("/console").status_code == 403
            for robot in ["cerber-02", "cerber"]:
                target = f"/api/auth/robots/{robot}"
                assert client.post(target + "/challenge").is_success
                assert client.post(target + "/verify", json=next_code()).is_success
                assert client.get("/api/auth/status").json()["robot_id"] == robot
            now[0] += GRANT_SECONDS + 1
            assert set(
                client.get("/api/auth/status").json()["remembered_robot_ids"]
            ) == {"cerber", "cerber-02"}
            assert client.post("/api/auth/robots/cerber-02/disconnect").is_success
            assert client.get("/api/auth/status").json()["robot_ids"] == ["cerber"]
            assert client.get("/console").status_code == 200
            status = client.get("/api/status").json()
            assert status["recovery"]["quality"] is None and not status["camera"]["ok"]
            assert client.post("/whep").status_code == 503
            assert client.get("/api/voice").json()["ok"] is False
            for action in ("listen", "talk", "take", "transcript", "handover"):
                assert client.post(f"/voice/operator/{action}", json={"on": True}).status_code == 503
            assert client.get("/panel").status_code == 200
            floors = client.get("/api/floors").json()
            assert [level["id"] for level in floors["floors"]] == ["level-0", "level-1"]
            assert client.post("/api/floors/current", json={"id": "level-1"}).is_success
            upstairs = client.get("/api/fleet/cerber/overview").json()["site"]
            assert upstairs["planning_map_name"] == client.get("/api/map").json()["map"]["name"] == "demo-floor-1"
            assert len(client.get("/api/areas").json()["areas"]) == 33
            assert client.post("/api/floors/current", json={"id": "level-0"}).is_success
            assert len(client.get("/api/areas").json()["areas"]) == 45
            nearest = client.get(
                "/api/places/nearest", params={"kinds": "exit", "x": 11.144, "y": -6.335}
            ).json()
            # The old plan drew a route to its central exit through unmodeled floor.
            assert nearest["place"] is None and nearest["path"] == []
            assert client.post("/api/places", json={"kind": "aed", "name": "Practice AED", "x": 43.8, "y": 2.102}).is_success
            dock = app.state.twin_hub.twin.pose
            nearby = client.get("/api/places/nearest", params={"kinds": "aed", "x": dock.x, "y": dock.y}).json()
            assert nearby["by"] == "path" and nearby["planned_on"] == "simulation"
            assert nearby["place"]["name"] == "Practice AED" and len(nearby["path"]) > 1
            assert (tmp_path / "station-floor" / "demo-floor.yaml").is_file()
            origin = client.get("/api/fleet/cerber/overview").json()["location_context"]
            assert origin["origin"] == "simulation_pin" and origin["observed_at"] is None
            assert client.post("/api/fleet/cerber/research").status_code == 503  # offline preview has no Tavily key
            assert client.post("/api/fleet/cerber-02/research").status_code == 503
            now[0] = SESSION_SECONDS
            assert client.get("/api/auth/status").json()["robot_ids"] == []
            assert client.get("/api/fleet").status_code == 401
            assert client.post("/api/auth/logout").is_success
            assert not client.cookies.get("medbot_preview_18057_session")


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


def test_selected_station_map_is_shared_with_hub_and_has_no_assumed_venue(tmp_path):
    preview = runpy.run_path(str(PREVIEW))
    scan = tmp_path / "Campus west.yaml"
    shutil.copyfile(preview["DEMO_FLOOR"] / "demo-floor.yaml", scan)
    shutil.copyfile(preview["DEMO_FLOOR"] / "demo-floor.png", tmp_path / "demo-floor.png")
    with patch.dict(os.environ):
        app = preview["preview_app"](tmp_path, "sample", 18057, station_map=scan)
        with TestClient(app, base_url="http://127.0.0.1:18057"):
            assert app.state.panel.map_file == scan
            assert app.state.panel.floor_map["name"] == "Campus west"
            assert not (tmp_path / "station-floor").exists()
            assert all(isinstance(driver.link, SimulatedLink) for driver in app.state.fleet.drivers.values())


def test_service_preview_replays_earlier_simulated_mission_with_terminal_auth(
    tmp_path, monkeypatch, capsys
):
    preview_app = runpy.run_path(str(PREVIEW))["preview_app"]
    settings = tmp_path / ".env"
    settings.write_text(
        "TAVILY_API_KEY=test-venue\nGEMINI_API_KEY=test-model\n"
        "CLICKHOUSE_CREATE_TABLE=0\n"
        "VONAGE_API_SECRET=test-sms\nMEDBOT_MEDIC_PHONE=+12025550142\n"
        "MEDBOT_STATION_POSE_TOKEN=station-secret\n"
    )
    monkeypatch.setitem(preview_app.__globals__, "LOCAL_ENV", settings)
    state = tmp_path / "persistent"
    station_db = tmp_path / "station.sqlite3"
    environment = {
        "XDG_STATE_HOME": str(state),
        "MEDBOT_EVENTS_DB": str(station_db),
        "MEDBOT_CLIPS_DIR": str(tmp_path / "station-clips"),
        "VONAGE_API_KEY": "test-sms-key",
    }
    base = "http://127.0.0.1:18057"
    password = secrets.token_urlsafe(12)
    with patch.dict(os.environ, environment, clear=True):
        first = preview_app(tmp_path / "run-1", password, 18057, services=True)
        assert os.environ["TAVILY_API_KEY"] == "test-venue"
        assert os.environ["GEMINI_API_KEY"] == "test-model"
        assert Path(os.environ["MEDBOT_CLIPS_DIR"]) == state / "medbot" / "preview-clips"
        assert {
            "VONAGE_API_SECRET",
            "VONAGE_API_KEY",
            "MEDBOT_MEDIC_PHONE",
            "MEDBOT_STATION_POSE_TOKEN",
        }.isdisjoint(os.environ)
        assert all(
            isinstance(d.link, SimulatedLink)
            for d in first.state.fleet.drivers.values()
        )
        with TestClient(first, base_url=base) as client:
            assert "verification codes in Terminal" in client.get("/login").text
            login = client.post(
                "/api/auth/login", json={"username": "medic", "password": password}
            )
            assert login.is_success
            code = re.search(
                r"New preview verification code: (\d{6})", capsys.readouterr().out
            )[1]
            assert client.post("/api/auth/login/verify", json={"code": code}).is_success
            status = client.get("/api/fleet/cerber-02/overview").json()
            assert status["telemetry"]["clickhouse_configured"] is False
            first_mission = status["mission_id"]
    spool = state / "medbot" / "preview.sqlite3"
    assert spool.is_file()
    with closing(sqlite3.connect(spool)) as db:
        pending = dict(
            db.execute(
                "SELECT event_id, json_extract(body, '$.kind') FROM events "
                "WHERE mission_id=? AND exported=0",
                (first_mission,),
            )
        )
    assert {"mission_started", "mission_ended"} <= set(pending.values())

    seen = {}
    delivered = Event()

    def insert(request):
        assert request.url.params["query"].startswith("INSERT INTO medbot_fleet_events")
        for raw in request.content.splitlines():
            row = json.loads(raw)
            if row["mission_id"] == first_mission:
                seen[row["event_id"]] = row["kind"]
        if seen == pending:
            delivered.set()
        return httpx.Response(200)

    with patch.dict(
        os.environ,
        {**environment, "CLICKHOUSE_URL": "https://archive.invalid"},
        clear=True,
    ):
        second = preview_app(tmp_path / "run-2", password, 18057, services=True)
        second.state.fleet.recorder._transport = httpx.MockTransport(insert)
        with TestClient(second, base_url=base):
            assert delivered.wait(timeout=4), (
                "The second launch should replay the first mission."
            )
    assert not station_db.exists()
    assert not (tmp_path / "station-clips").exists()


@pytest.mark.parametrize("sms", [False, True])
@pytest.mark.parametrize("services", [False, True])
def test_services_cli_enables_partner_access_independently_of_sms(
    tmp_path, monkeypatch, services, sms
):
    main = runpy.run_path(str(PREVIEW))["main"]
    monkeypatch.syspath_prepend(str(PREVIEW.parent))
    import prepare_fleet_scan

    monkeypatch.setattr(prepare_fleet_scan, "find_release_capture", lambda: None)
    account = Mock(return_value=(Mock(username="medic"), "exercise-password"))
    app = Mock()
    socket = MagicMock()
    socket.getsockname.return_value = ("127.0.0.1", 18059)
    flags = [flag for flag, on in [("--services", services), ("--sms", sms)] if on]
    monkeypatch.setattr("sys.argv", [str(PREVIEW), *flags])
    monkeypatch.setattr("uvicorn.Server.run", lambda *args, **kwargs: None)
    settings = tmp_path / ".env"
    with patch.dict(
        main.__globals__,
        LOCAL_ENV=settings,
        sms_account=account,
        open_listener=Mock(return_value=socket),
        preview_app=app,
    ):
        main()
    app.assert_called_once()
    assert app.call_args.kwargs["services"] is services
    if sms:
        account.assert_called_once_with(settings)
        assert app.call_args.kwargs["sms_auth"] is account.return_value[0]
    else:
        account.assert_not_called()
        assert app.call_args.kwargs["sms_auth"] is None


def test_sms_mode_uses_verify_after_password_and_again_for_selected_robot(
    tmp_path, monkeypatch, capsys
):
    import getpass
    import sys
    from uuid import uuid4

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
