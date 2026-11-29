"""The hub's three faces against a running medbot (uvicorn in a thread, 127.0.0.1, a free port).

The registry is the one source: every enabled tool is on HTTP (with OpenAPI)
and on MCP with the same input, and the three faces give the same answer.
Scopes hold on every face. A real MCP client lists and calls the tools over
streamable HTTP, and over stdio through medbot-mcp.
"""

import json
import socket
import sys
import threading
import time
from importlib.metadata import EntryPoint
from pathlib import Path
from types import SimpleNamespace

import httpx
import httpx2
import pytest
import uvicorn
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

from medbot.app import create_app
from medbot.hub import registry
from medbot.hub.api import GROUP
from medbot.hub.config import HubConfig
from medbot.hub.grants import Principal
from medbot.incidents.folder import NO_MAP
from medbot.lite3 import FullStick, Lite3Link

ROOT = Path(__file__).resolve().parents[1]
RESEARCH_SRC = ROOT / "plugins" / "medbot-research" / "src"
sys.path.insert(0, str(RESEARCH_SRC))
VENUE = {"venue": "City Hall", "locality": "Testtown", "date": "2026-11-28"}


class FakePhone:
    """The phone listener as create_app uses it, with one placed, fresh pose."""

    tracker = SimpleNamespace(place=None)
    address = "127.0.0.1:0"

    async def start(self):
        pass

    def close(self):
        pass

    def snapshot(self):
        return {"state": "ok", "age": 0.04, "track": "normal", "pose": {"x": 1.25, "y": -0.5, "heading": 0.75}, "placed_by": "operator", "not_placed_why": None}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    data = tmp_path_factory.mktemp("hub")
    config = HubConfig.load(data)
    config.enabled = ["research"]
    config.save()
    mp = pytest.MonkeyPatch()
    mp.setenv("MEDBOT_HUB_NO_KEYCHAIN", "1")
    mp.setenv("TAVILY_API_KEY", "offline-test-key")
    from medbot import fleet_partners

    async def research(venue, locality, *, on_date, topics, api_key):
        assert venue == VENUE["venue"] and on_date.isoformat() == VENUE["date"]
        assert locality == VENUE["locality"] and topics and api_key == "offline-test-key"
        return {"sources": [], "schedule": None, "retrieved_at": "2026-11-28T12:00:00+00:00"}

    mp.setattr(fleet_partners, "search_venue", research)
    real = registry.discover
    mp.setattr(registry, "discover", lambda: real() + [EntryPoint("research", "medbot_research:plugin", GROUP)])
    port = free_port()
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False, insecure=True)
    app = create_app(link, "rtsp://127.0.0.1:1/x", port, spawn_video=False, data_dir=data, phone=FakePhone())
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.05)
    hub = app.state.hub

    def token(*scopes, role="agent", allow_write=False):
        made, _ = hub.tokens.create(role, set(scopes), {hub.config.robot_id}, "test", 3600, hub.known_scopes(), allow_write)
        return made

    yield SimpleNamespace(url=f"http://127.0.0.1:{port}", port=port, hub=hub, data=data, token=token)
    srv.should_exit = True
    thread.join(10)
    mp.undo()


def post(server, path, token=None, body=None, **headers):
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.post(server.url + "/api/v1" + path, json=body, headers=headers, timeout=10)


async def mcp(server, token, work):
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=httpx2.Timeout(30.0, read=60.0)) as http:
        async with Client(streamable_http_client(server.url + "/mcp/", http_client=http)) as client:
            return await work(client)


def plain(schema):
    """A JSON schema without titles, with $refs resolved: what the faces must agree on."""
    defs = schema.get("$defs", {})

    def walk(v):
        if isinstance(v, dict):
            if "$ref" in v:
                return walk(defs[v["$ref"].rsplit("/", 1)[-1]])
            return {k: walk(x) for k, x in v.items() if k not in ("title", "$defs")}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    return walk(schema)


async def test_the_registry_the_openapi_schema_and_the_mcp_tool_list_agree(server):
    tools = {t.id: (e, t) for e, t in server.hub.tools()}
    assert {"position.get", "map.get", "map.cell", "record.events", "record.append", "incidents.list", "hub.plugins", "research.venue"} <= set(tools)
    openapi = httpx.get(server.url + "/api/v1/openapi.json").json()
    mcp_tools = await mcp(server, server.token("record:read"), lambda c: c.list_tools())
    by_name = {t.name: t for t in mcp_tools.tools}
    for tool_id, (entry, tool) in tools.items():
        model, out = tool.models()
        op = openapi["paths"][f"/{entry.name}/{tool.verb}"]["post"]
        assert op["operationId"] == tool.mcp_name
        assert tool.mcp_name in by_name, tool_id
        want = plain(model.model_json_schema())
        got = plain(by_name[tool.mcp_name].input_schema)
        assert set(got.get("properties", {})) == set(want.get("properties", {})), tool_id
        assert set(got.get("required", [])) == set(want.get("required", [])), tool_id
        for name, prop in want.get("properties", {}).items():
            for key in ("minimum", "maximum", "pattern", "maxLength", "enum", "default"):
                if key in prop:
                    assert got["properties"][name].get(key) == prop[key], (tool_id, name, key)
        assert by_name[tool.mcp_name].output_schema is not None


async def test_the_three_faces_give_the_same_answer(server):
    every = server.token("position:read", "map:read", "research:query", "incidents:read")
    for tool_id, args in (("position.get", {}), ("map.get", {}), ("incidents.list", {}), ("research.venue", VENUE)):
        entry, verb = tool_id.split(".")
        python = server.hub.call(tool_id, Principal.system(), args).model_dump(mode="json", by_alias=True)
        http = post(server, f"/{entry}/{verb}", every, args).json()
        result = await mcp(server, every, lambda c: c.call_tool(tool_id.replace(".", "_"), args))
        assert not result.is_error, result.content
        for answer in (python, http, result.structured_content):
            answer.pop("retrieved_at", None)
        assert python == http == result.structured_content, tool_id
    assert python["source"] == "live" and python["claims"] == [] and python["unknowns"]
    pos = server.hub.call("position.get", Principal.system())
    assert (pos.state, pos.x, pos.y, pos.placed_by) == ("live", 1.25, -0.5, "operator")


async def test_a_research_only_token_cannot_read_position_on_any_face(server):
    research = server.token("research:query")
    r = post(server, "/position/get", research)
    assert r.status_code == 403 and r.json()["detail"] == "needs scope position:read"
    result = await mcp(server, research, lambda c: c.call_tool("position_get", {}))
    assert result.is_error and "needs scope position:read" in result.content[0].text
    assert post(server, "/research/venue", research, VENUE).json()["source"] == "live"
    with pytest.raises(Exception):
        await mcp(server, research, lambda c: c.read_resource("medbot://position/now"))


def test_no_token_and_a_foreign_origin_are_refused(server):
    assert post(server, "/hub/plugins").status_code == 401
    assert post(server, "/hub/plugins", "mbh_aaaaaaaaaa." + "A" * 43).status_code == 401
    assert post(server, "/hub/plugins", server.token("record:read"), Origin="https://evil.example").status_code == 403
    r = httpx.post(server.url + "/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401
    assert httpx.get(server.url + "/hub/api/plugins", headers={"Host": "evil.example"}).status_code == 403


async def test_an_mcp_client_lists_reads_and_appends(server):
    writer = server.token("record:read", "record:append", "position:read", allow_write=True)

    async def work(c):
        names = [t.name for t in (await c.list_tools()).tools]
        resources = [str(r.uri) for r in (await c.list_resources()).resources]
        appended = await c.call_tool("record_append", {"kind": "note.added", "data": {"text": "Door B is locked"}})
        read = await c.read_resource("medbot://position/now")
        return names, resources, appended, read

    names, resources, appended, read = await mcp(server, writer, work)
    assert "research_venue" in names and not any(n.startswith("drive_") for n in names)
    assert "medbot://record/recent" in resources
    event = appended.structured_content
    assert event["kind"] == "note.added" and event["actor"]["role"] == "agent" and event["source"]["face"] == "mcp" and event["schema"] == "medbot.event/1"
    assert json.loads(read.contents[0].text)["state"] == "live"
    kinds = [e["kind"] for e in post(server, "/record/events", writer, {"after": 0, "limit": 500}).json()["events"]]
    assert "access.token_used" in kinds and "note.added" in kinds


def test_the_hub_page_lists_the_plugins(server):
    assert httpx.get(server.url + "/hub").status_code == 200
    assert httpx.get(server.url + "/hub/static/hub.js").status_code == 200
    assert httpx.get(server.url + "/hub/static/../app.py").status_code == 404
    data = httpx.get(server.url + "/hub/api/plugins").json()
    states = {p["name"]: p["state"] for p in data["plugins"]}
    assert states["research"] == "live" and states["drive"] == "not_wired" and states["position"] == "live"


async def test_the_stdio_face_bridges_to_the_running_server(server):
    token = server.token("position:read", "record:read")
    params = StdioServerParameters(
        command=sys.executable, args=["-c", "from medbot.hub.cli import mcp_main; mcp_main()", "--server", server.url, "--data-dir", str(server.data)],
        env={"MEDBOT_HUB_TOKEN": token, "MEDBOT_HUB_NO_KEYCHAIN": "1"},
    )  # fmt: skip
    async with Client(params) as c:
        names = [t.name for t in (await c.list_tools()).tools]
        pos = await c.call_tool("position_get", {})
        refused = await c.call_tool("incidents_list", {})
    assert "position_get" in names
    assert pos.structured_content["x"] == 1.25
    assert refused.is_error and "needs scope incidents:read" in refused.content[0].text


def test_the_hub_writes_to_the_panels_mission(server):
    # No mission_id in hub.toml: the panel's mission folder (one for each map; no map here) names it, and both write one log.
    assert server.hub.config.mission_id == NO_MAP
    env = server.hub.emit("note.test", {"text": "one log"}, None, "python", "t")
    assert env.mission_id == NO_MAP
    assert server.hub.store().path.parent == server.data / NO_MAP
