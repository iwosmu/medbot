"""The hub's own plugin: what is installed, and who the caller is. Any valid token may call it."""

from __future__ import annotations

from pydantic import BaseModel

from ..api import Call, Plugin, Resource, Tool


class ToolInfo(BaseModel):
    id: str
    mcp: str
    http: str
    scope: str
    robot: bool
    summary: str


class ResourceInfo(BaseModel):
    uri: str
    http: str
    scope: str
    robot: bool
    summary: str


class PluginInfo(BaseModel):
    name: str
    package: str
    builtin: bool
    enabled: bool
    state: str  # live, stand_in, unavailable, not_wired, failed, disabled
    reason: str
    version: str
    summary: str
    issue: int | None
    owner: str
    tools: list[ToolInfo]
    resources: list[ResourceInfo]
    scopes: dict[str, str]
    events: list[str]
    secrets: list[str]  # names only, never values
    planned: list[str]


class Caller(BaseModel):
    role: str
    token_id: str
    scopes: list[str]
    robots: list[str]
    expires_at: float | None


class HubFacts(BaseModel):
    mission_id: str
    robot_id: str
    run: str
    software: str


class Plugins(BaseModel):
    hub: HubFacts
    caller: Caller
    plugins: list[PluginInfo]


def plugins(call: Call) -> Plugins:
    """Every installed plugin with its state, tools and scopes; and the caller's own scopes."""
    hub = call.ctx.services["hub"]
    p = call.principal
    caller = Caller(role=p.role, token_id=p.actor_id, scopes=sorted(p.scopes) if not p.every_scope else ["*"], robots=sorted(p.robots) if not p.every_scope else ["*"], expires_at=p.expires_at)
    facts = HubFacts(mission_id=hub.config.mission_id, robot_id=hub.config.robot_id, run=hub.config.run, software=hub.software)
    return Plugins(hub=facts, caller=caller, plugins=hub.describe())


plugin = Plugin(
    name="hub",
    version="0.1.0",
    summary="What is installed in this medbot, each plugin's state, tools and scopes, and the caller's own scopes",
    owner="iwosmu",
    scopes={
        "access:connect": "connect to a robot after a second factor (the access plugin, #17; not built)",
        "access:admin": "make and revoke tokens through a face (not built: the CLI does it)",
    },
    events=["access.token_used"],
    tools=[Tool("hub.plugins", plugins, scope="", summary="List the installed plugins, their state, tools and the scope each needs, and the caller's scopes")],
    resources=[Resource("plugins", plugins, scope="", summary="The same as hub.plugins")],
)
