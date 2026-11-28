"""The hub's core with no server: the registry and its rules, grants, the envelope through the store, config, the skeleton."""

import json
import os
import stat
import subprocess
import sys
import time
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
from pydantic import ValidationError

from medbot.hub import registry
from medbot.hub.api import GROUP, Refused, Unavailable
from medbot.hub.config import HubConfig
from medbot.hub.core import Failed, Hub
from medbot.hub.envelope import Envelope, from_store, ulid
from medbot.hub.grants import Principal, TokenStore, parse_ttl
from medbot.incidents.store import Store

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "medbot-research" / "src"))  # the separate package, without installing it
BUILTINS = {"hub", "position", "map", "record", "incidents", "assess", "camera", "drive"}


def ep(name, attr, module="hub_plugins"):
    return EntryPoint(name, f"{module}:{attr}", GROUP)


@pytest.fixture(autouse=True)
def no_keychain(monkeypatch):
    monkeypatch.setenv("MEDBOT_HUB_NO_KEYCHAIN", "1")


def hub_with(tmp_path, *extra, enable=(), start=True):
    HubConfig.load(tmp_path)  # makes hub.toml
    if enable:
        c = HubConfig.load(tmp_path)
        c.enabled = list(enable)
        c.save()
    return Hub(tmp_path, points=registry.discover() + list(extra), start=start)


# --- the registry ---------------------------------------------------------------


def test_the_builtins_register_through_the_entry_point_group(tmp_path):
    hub = hub_with(tmp_path)
    found = {e.name: e for e in hub.entries}
    assert BUILTINS <= set(found)
    assert all(found[n].builtin and found[n].ok and found[n].enabled for n in BUILTINS)


def test_an_installed_plugin_starts_disabled_until_enabled(tmp_path):
    hub = hub_with(tmp_path, ep("echo", "good"))
    assert hub.entry("echo").ok and not hub.entry("echo").enabled
    assert "echo.say" not in {t.id for _, t in hub.tools()}
    hub = hub_with(tmp_path, ep("echo", "good"), enable=["echo"])
    assert "echo.say" in {t.id for _, t in hub.tools()}


@pytest.mark.parametrize(
    "point, why",
    [
        (EntryPoint("ghost", "hub_no_such_module:plugin", GROUP), "does not import: ModuleNotFoundError"),
        (ep("number", "not_a_plugin"), "names a int, not a medbot.hub.api.Plugin"),
        (ep("wrong", "wrong_name"), "its manifest says 'other'"),
        (ep("drive", "reserved"), "another plugin is already called 'drive'"),
        (ep("evil", "drive_tool"), "may not define the tool 'drive.go'"),
        (ep("evil2", "drive_scope"), "outside its own namespace"),
        (ep("sneaky", "foreign_event"), "outside its own family"),
        (ep("loose", "no_scope"), "needs a scope"),
        (ep("untyped", "untyped"), "must return a pydantic model"),
    ],
)
def test_a_broken_plugin_is_failed_with_its_reason_and_the_others_work(tmp_path, point, why):
    hub = hub_with(tmp_path, point, ep("echo", "good"), enable=[point.name, "echo"])
    broken = [e for e in hub.entries if e.value == point.value][0]
    assert broken.error and why in broken.error
    assert hub.status(broken).state == "failed"
    assert hub.call("echo.say", Principal.system(), {"text": "hi"}).text == "hi"
    assert hub.call("record.events", Principal.system(), {}).last >= 0


def test_a_plugin_named_drive_from_elsewhere_is_refused_even_alone(tmp_path):
    assert "reserved" in registry.check_manifest(__import__("hub_plugins").reserved, builtin=False)


def test_a_start_that_raises_fails_that_plugin_only(tmp_path):
    hub = hub_with(tmp_path, ep("fragile", "start_raises"), enable=["fragile"])
    assert "OSError: the service is down" in hub.entry("fragile").error
    assert hub.entry("position").started


def test_no_tool_on_any_face_can_move_the_robot(tmp_path):
    hub = hub_with(tmp_path)
    tools = {t.id for _, t in hub.tools()}
    assert not any(t.startswith("drive.") for t in tools)
    assert hub.status(hub.entry("drive")).state == "not_wired"
    # The hub never imports the driver or the robot link.
    for path in (ROOT / "src/medbot/hub").rglob("*.py"):
        text = path.read_text()
        assert "medbot.drive" not in text and "from ..drive" not in text and "lite3" not in text, path


# --- calls and grants ------------------------------------------------------------


def make(hub, role="agent", scopes=(), allow_write=False, robots=None):
    token, record = hub.tokens.create(role, set(scopes), set(robots or [hub.config.robot_id]), "test", 3600, hub.known_scopes(), allow_write)
    return token, hub.tokens.verify(token)


def test_machine_token_is_scoped_to_its_own_hub_routes(tmp_path):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from medic_gateway import create_enrolled_app
    from medbot.fleet_sites import SimulatedLink

    base = "http://127.0.0.1:8000"
    app = create_enrolled_app(SimulatedLink(), "", 8000, spawn_video=False, data_dir=tmp_path)
    with TestClient(app, base_url=base) as client:
        token, _ = make(app.state.hub, scopes={"record:read"})
        headers = {"Authorization": "Bearer " + token}
        response = client.post("/api/v1/hub/plugins", json={}, headers=headers)
        assert response.status_code == 200
        for method, path in (
            ("POST", "/api/stop"), ("POST", "/api/walk/plan"), ("POST", "/api/search/plan"),
            ("POST", "/api/recovery/resume"), ("GET", "/voice/operator/transcript"),
            ("GET", "/api/incidents"), ("POST", "/whep"),
        ):
            assert client.request(method, path, headers=headers).status_code == 401
        with client.websocket_connect("ws://127.0.0.1:8000/ws/walk", headers=headers) as ws:
            with pytest.raises(WebSocketDisconnect) as denied:
                ws.receive_json()
            assert denied.value.code == 4403


def test_a_research_only_token_cannot_read_position(tmp_path):
    hub = hub_with(tmp_path, EntryPoint("research", "medbot_research:plugin", GROUP), enable=["research"])
    _, p = make(hub, scopes={"research:query"})
    with pytest.raises(Refused, match="needs scope position:read"):
        hub.call("position.get", p)
    assert hub.call("research.venue", p, {"venue": "Fixture Hall", "locality": "Testtown", "date": "2026-11-28"}).source == "fixture"


def test_a_robot_tool_needs_a_grant_for_this_robot(tmp_path):
    hub = hub_with(tmp_path)
    _, p = make(hub, scopes={"position:read"}, robots={"robot-b"})
    with pytest.raises(Refused, match="no grant for the robot robot-a"):
        hub.call("position.get", p)


def test_an_agent_is_read_only_unless_allowed_and_never_confirms(tmp_path):
    hub = hub_with(tmp_path)
    with pytest.raises(ValueError, match="read-only by default"):
        make(hub, scopes={"record:append"})
    with pytest.raises(ValueError, match="may never hold drive:confirm"):
        make(hub, scopes={"drive:confirm"}, allow_write=True)
    with pytest.raises(ValueError, match="name the scopes"):
        make(hub)
    with pytest.raises(ValueError, match="no installed plugin defines"):
        make(hub, scopes={"telepathy:read"})


def test_tokens_are_stored_hashed_and_revoke_expire_work(tmp_path):
    hub = hub_with(tmp_path)
    token, p = make(hub, scopes={"record:read"})
    raw = (tmp_path / "hub-tokens.json").read_text()
    assert token not in raw and token.split(".")[1] not in raw
    assert stat.S_IMODE(os.stat(tmp_path / "hub-tokens.json").st_mode) == 0o600
    assert hub.tokens.verify(token[:-1] + ("A" if token[-1] != "A" else "B")) is None
    assert hub.tokens.verify(token, now=time.time() + 7200) is None  # expired
    # A revoke by another process (the CLI) is seen at the next check.
    assert TokenStore.at(tmp_path).revoke(p.token_id)
    assert hub.tokens.verify(token) is None


def test_parse_ttl():
    assert parse_ttl("8h") == 28800 and parse_ttl("30m") == 1800
    for bad in ("0s", "31d", "eight"):
        with pytest.raises(ValueError):
            parse_ttl(bad)


def test_a_tool_that_raises_gives_the_kind_of_error_only(tmp_path):
    hub = hub_with(tmp_path, ep("echo", "good"), enable=["echo"])
    with pytest.raises(Failed) as e:
        hub.call("echo.boom", Principal.system(), {"text": "x"})
    assert "RuntimeError" in str(e.value) and "secret detail" not in str(e.value)


def test_a_disabled_plugin_offers_nothing(tmp_path):
    hub = hub_with(tmp_path, ep("echo", "good"))
    with pytest.raises(Unavailable):
        hub.call("echo.say", Principal.system(), {"text": "x"})


def test_a_plugin_reads_only_its_own_secrets(tmp_path, monkeypatch):
    hub = hub_with(tmp_path, EntryPoint("research", "medbot_research:plugin", GROUP), enable=["research"])
    monkeypatch.setenv("TAVILY_API_KEY", "placeholder-not-a-key")
    entry = hub.entry("research")
    assert entry.ctx.secret("TAVILY_API_KEY") == "placeholder-not-a-key"
    with pytest.raises(Refused):
        entry.ctx.secret("GEMINI_API_KEY")
    assert "placeholder-not-a-key" not in json.dumps(hub.describe())
    assert entry.ctx.services == {}  # no driver, no phone, no store for a plugin from elsewhere


# --- the envelope -----------------------------------------------------------------


def test_the_envelope_round_trips_through_the_store(tmp_path):
    hub = hub_with(tmp_path)
    token, p = make(hub, scopes={"record:read", "record:append"}, allow_write=True)
    written = hub.call("record.append", p, {"kind": "note.added", "data": {"text": "Door B is locked"}, "correlation_id": "c1"}, "mcp", "s1")
    assert written.actor.role == "agent" and written.actor.id == p.actor_id and written.source.face == "mcp"
    # Read back by a new store from the file, as after a restart.
    fresh = Store(tmp_path)
    line = [e for e in fresh.events_after(0)[0] if e["kind"] == "note.added"][0]
    back = from_store(line, hub.config.mission_id, hub.config.robot_id)
    assert back == written
    assert back.as_dict()["schema"] == "medbot.event/1"
    # The panel's own lines read back lifted, not lost.
    fresh.create("fire", 1.0, 2.0)
    lifted = from_store([e for e in fresh.events_after(0)[0] if e["kind"] == "incident.created"][0])
    assert lifted.event_id.startswith("local-") and lifted.actor.role == "system" and lifted.data["type"] == "fire"


def test_a_caller_cannot_forge_a_reserved_family_or_a_secret(tmp_path):
    hub = hub_with(tmp_path)
    _, p = make(hub, scopes={"record:append"}, allow_write=True)
    for kind in ("access.granted", "drive.proposed", "incident.created", "research.brief_made"):
        with pytest.raises(ValidationError):
            hub.call("record.append", p, {"kind": kind, "data": {}})
    for data in ({"api_key": "x"}, {"nested": {"password": "x"}}, {"otp": "1"}, {"big": "x" * 9000}):
        with pytest.raises(ValidationError):
            hub.call("record.append", p, {"kind": "note.added", "data": data})


def test_ulids_sort_by_time():
    a, b = ulid(1_700_000_000.0), ulid(1_700_000_001.0)
    assert len(a) == 26 and a < b


def test_an_event_kind_is_family_dot_verb():
    with pytest.raises(ValidationError):
        Envelope.model_validate({"event_id": "x", "mission_id": "m", "robot_id": "r", "kind": "Bad Kind", "actor": {"role": "system", "id": "medbot"},
                                 "source": {"face": "python", "session": "s", "seq": 1}, "observed_at": "t", "run": "stand_in", "versions": {"software": "0"}})  # fmt: skip


# --- config and the CLI -----------------------------------------------------------


def test_hub_toml_round_trips_and_a_bad_one_is_refused(tmp_path):
    c = HubConfig.load(tmp_path)
    c.enabled, c.plugins = ["research"], {"research": {"max_results": 3, "name": 'quote " here'}}
    c.save()
    again = HubConfig.load(tmp_path)
    assert again.mission_id == c.mission_id and again.enabled == ["research"] and again.plugins["research"]["name"] == 'quote " here'
    (tmp_path / "hub.toml").write_text("[hub\n")
    with pytest.raises(ValueError):
        HubConfig.load(tmp_path)


def test_a_bad_hub_toml_does_not_stop_medbot(tmp_path):
    from medic_gateway import create_enrolled_app, medic_client
    from medbot.lite3 import FullStick, Lite3Link

    (tmp_path / "hub.toml").write_text("not toml [")
    app = create_enrolled_app(Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False), "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, data_dir=tmp_path)
    with medic_client(app, base_url="http://127.0.0.1:8000", control=True) as client:
        assert client.get("/api/status").status_code == 200
        assert client.post("/api/v1/hub/plugins").status_code == 404  # the hub is off


def run_cli(tmp_path, *args):
    env = dict(os.environ, MEDBOT_HUB_NO_KEYCHAIN="1")
    return subprocess.run([sys.executable, "-m", "medbot", "hub", *args, "--data-dir", str(tmp_path)], capture_output=True, text=True, env=env, timeout=60)


def test_the_cli_lists_enables_and_makes_tokens(tmp_path):
    out = run_cli(tmp_path, "list", "--json")
    rows = {r["name"]: r for r in json.loads(out.stdout)}
    assert BUILTINS <= set(rows) and rows["drive"]["tools"] == []
    assert run_cli(tmp_path, "disable", "camera").returncode == 0
    assert "camera" in HubConfig.load(tmp_path).disabled
    made = run_cli(tmp_path, "token", "create", "--role", "agent", "--scope", "record:read")
    token = made.stdout.strip()
    assert made.returncode == 0 and TokenStore.at(tmp_path).verify(token).scopes == {"record:read"}
    refused = run_cli(tmp_path, "token", "create", "--role", "agent", "--scope", "drive:confirm", "--allow-write")
    assert refused.returncode == 1 and "may never hold" in refused.stderr
    assert run_cli(tmp_path, "doctor").returncode == 0


def test_hub_new_writes_a_plugin_that_keeps_the_rules_and_passes_its_test(tmp_path):
    out = run_cli(tmp_path, "new", "weather", "--dir", str(tmp_path / "plugins"))
    assert out.returncode == 0, out.stderr
    root = tmp_path / "plugins" / "medbot-weather"
    assert (root / "pyproject.toml").exists() and (root / "README.md").exists()
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(root / "src"), str(ROOT / "src"), os.environ.get("PYTHONPATH", ""))))
    test = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(root / "tests")], capture_output=True, text=True, env=env, timeout=120, cwd=root)
    assert test.returncode == 0, test.stdout + test.stderr
