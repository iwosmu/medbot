"""What a plugin sees: the manifest (Plugin, Tool, Resource, Setting), its context, and a call.

A side project is a Python package with one entry point in the group
"medbot.capabilities" that names one Plugin object. The hub makes the three
faces (Python, HTTP, MCP) from it. docs/ARCHITECTURE.md §5 is the reference.

A plugin gets its settings, its own declared secrets, emit() for its own event
kinds, its own folder, the mission and robot ids and a logger. It does not get
the Driver, the robot link, the phone listener or the store: only the built-in
plugins (whose package is medbot itself) get ctx.services.
"""

from __future__ import annotations

import inspect
import logging
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict

GROUP = "medbot.capabilities"
STATES = ("live", "stand_in", "unavailable", "not_wired")
Source = Literal["live", "stand_in", "fixture"]


class NoInput(BaseModel):
    """The input of a tool that takes nothing."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Setting:
    type: type
    default: Any
    summary: str


@dataclass(frozen=True)
class Status:
    """What check() says. state: live, stand_in, unavailable or not_wired. reason: one sentence a person can act on."""

    state: str
    reason: str = ""


@dataclass(frozen=True)
class Tool:
    """One operation. run(call, args: InputModel) -> OutputModel, or run(call) -> OutputModel.

    id: "<plugin>.<verb>". robot: the tool reads or acts on this robot, so the token needs a grant for it.
    blocking: run() may wait on the network; the faces run it in a thread.
    """

    id: str
    run: Callable[..., BaseModel]
    scope: str
    summary: str
    robot: bool = False
    blocking: bool = False

    @property
    def verb(self) -> str:
        return self.id.split(".", 1)[1]

    @property
    def mcp_name(self) -> str:
        return self.id.replace(".", "_")

    def models(self) -> tuple[type[BaseModel], type[BaseModel]]:
        """(input model, output model) from run's type hints. Raises TypeError."""
        return models_of(self.run, takes_input=True)


@dataclass(frozen=True)
class Resource:
    """A read-only document: read(call) -> OutputModel. MCP medbot://<plugin>/<name>, HTTP GET /api/v1/<plugin>/<name>."""

    name: str
    read: Callable[..., BaseModel]
    scope: str
    summary: str
    robot: bool = False

    def model(self) -> type[BaseModel]:
        return models_of(self.read, takes_input=False)[1]


@dataclass(frozen=True)
class Plugin:
    """The manifest: one object, declared in code. See docs/ARCHITECTURE.md §5 for each field's rule."""

    name: str
    version: str
    summary: str
    issue: int | None = None
    owner: str = ""
    scopes: dict[str, str] = field(default_factory=dict)
    events: list[str] = field(default_factory=list)
    settings: dict[str, Setting] = field(default_factory=dict)
    secrets: list[str] = field(default_factory=list)
    tools: list[Tool] = field(default_factory=list)
    resources: list[Resource] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)  # tool ids that are designed, not built: shown on /hub, not offered
    start: Callable[[PluginContext], Any] | None = None
    check: Callable[[PluginContext, Any], Status] | None = None


def models_of(fn: Callable, takes_input: bool) -> tuple[type[BaseModel], type[BaseModel]]:
    """The input and output models of a run() or read() from its type hints. Raises TypeError."""
    try:
        hints = typing.get_type_hints(fn)
    except Exception as e:  # a hint that does not resolve
        raise TypeError(f"{getattr(fn, '__name__', fn)}: its type hints do not resolve: {e}") from None
    out = hints.pop("return", None)
    if not (isinstance(out, type) and issubclass(out, BaseModel)):
        raise TypeError(f"{getattr(fn, '__name__', fn)} must return a pydantic model (a return type hint)")
    names = list(inspect.signature(fn).parameters)
    rest = [hints.get(p) for p in names[1:]]  # the first is the call
    if not takes_input or not rest:
        if rest:
            raise TypeError(f"{fn.__name__} takes only the call")
        return NoInput, out
    if len(rest) != 1 or not (isinstance(rest[0], type) and issubclass(rest[0], BaseModel)):
        raise TypeError(f"{fn.__name__} takes the call and one pydantic model")
    return rest[0], out


class Refused(Exception):
    """The caller may not do this (a scope, a robot grant, a reserved event kind). HTTP 403; MCP a tool error."""


class Unavailable(Exception):
    """The capability cannot answer now (failed, disabled, its service is down). HTTP 503."""


class Invalid(ValueError):
    """The input is wrong in a way the model cannot express. HTTP 422."""


@dataclass
class PluginContext:
    """What a plugin gets at start() and in every call (call.ctx)."""

    name: str
    settings: dict[str, Any]
    folder: Path  # its own folder under the data folder; made on first use
    mission_id: str
    robot_id: str
    log: logging.Logger
    services: dict[str, Any]  # empty unless the plugin is built in
    _secret: Callable[[str], str | None]
    _emit: Callable[..., Any]
    _events: frozenset[str]

    def secret(self, name: str) -> str | None:
        """A secret the manifest declared, from the environment or the keychain; None when it is not set."""
        return self._secret(name)

    def emit(self, kind: str, data: dict, **envelope) -> Any:
        """Write an event as the system (not as a caller). kind must be in the manifest's events."""
        if kind not in self._events:
            raise Refused(f"{self.name} did not declare the event '{kind}'")
        return self._emit(kind, data, None, "python", f"plugin-{self.name}", **envelope)


@dataclass
class Call:
    """One call of a tool or resource: who calls, through which face, and the plugin's state."""

    ctx: PluginContext
    principal: Any  # grants.Principal
    face: str  # python, http, mcp
    session: str
    state: Any  # what start() returned

    @property
    def settings(self) -> dict[str, Any]:
        return self.ctx.settings

    def emit(self, kind: str, data: dict, **envelope) -> Any:
        """Write an event with this caller as the actor. kind must be in the manifest's events."""
        if kind not in self.ctx._events:
            raise Refused(f"{self.ctx.name} did not declare the event '{kind}'")
        return self.ctx._emit(kind, data, self.principal, self.face, self.session, **envelope)
