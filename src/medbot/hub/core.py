"""The hub: the plugins, the grants, the events, and call(): the one way every face runs a tool.

call() checks the caller's scope and robot grant, validates the input, runs
the tool, and validates the output. A tool that raises fails that call only.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from . import registry
from .api import Call, NoInput, Plugin, PluginContext, Refused, Resource, Status, Tool, Unavailable
from .config import HubConfig
from .envelope import Envelope, from_store, ulid, utc_ms
from .grants import Principal, TokenStore

log = logging.getLogger("medbot.hub")


class Failed(Exception):
    """The tool raised. The caller learns which tool and the kind of error, never the details."""


def software_version() -> str:
    try:
        return version("medbot")
    except PackageNotFoundError:
        return "unknown"


class Hub:
    """One per medbot process (and one per CLI command).

    services: what built-in plugins get (phone, floor_map, store, cloud). A
    plugin from elsewhere gets none of it. start=False reads the manifests
    without running any plugin's start() (the stdio bridge, 'hub list').
    """

    def __init__(self, data_dir: Path, *, services: dict | None = None, points: list | None = None, start: bool = True) -> None:
        self.data_dir = Path(data_dir)
        self.config = HubConfig.load(self.data_dir)
        self.tokens = TokenStore.at(self.data_dir)
        self.services = dict(services or {})
        self.services["hub"] = self
        self.software = software_version()
        self._store = self.services.get("store")
        self._mission_from_map = not self.config.mission_id
        if self._mission_from_map:
            # One mission for each map (incidents/folder.py): the folder of the log the panel writes names it.
            folder = getattr(self._store, "path", None)
            self.config.mission_id = folder.parent.name if folder is not None else "m-" + self.data_dir.name
        self._lock = threading.Lock()
        self._seqs: dict[str, int] = {}
        self._used: set[tuple[str, str]] = set()
        self.entries = registry.load(registry.discover() if points is None else points, self.config.is_enabled)
        for entry in self.entries:
            if entry.ok:
                entry.ctx = self._context(entry)
        if start:
            self.start()

    # --- plugins --------------------------------------------------------------

    def _context(self, entry: registry.Entry) -> PluginContext:
        plugin = entry.plugin
        given = self.config.plugins.get(entry.name, {})
        settings = {}
        for key, s in plugin.settings.items():
            v = given.get(key, s.default)
            try:
                settings[key] = v if isinstance(v, s.type) else s.type(v)
            except (TypeError, ValueError):
                log.warning("hub.toml: [plugins.%s] %s is not a %s; the default is used", entry.name, key, s.type.__name__)
                settings[key] = s.default
        return PluginContext(
            name=entry.name, settings=settings, folder=self.data_dir / "plugins" / entry.name,
            mission_id=self.config.mission_id, robot_id=self.config.robot_id, log=logging.getLogger(f"medbot.hub.{entry.name}"),
            services=self.services if entry.builtin else {},
            _secret=lambda name, e=entry: self.secret(e, name), _emit=self.emit, _events=frozenset(plugin.events),
        )  # fmt: skip

    def start(self) -> None:
        """Run start() of each enabled plugin. One that raises is failed; the others start."""
        for entry in self.entries:
            if not (entry.ok and entry.enabled) or entry.started:
                continue
            try:
                entry.state = entry.plugin.start(entry.ctx) if entry.plugin.start else None
                entry.started = True
            except Exception as e:
                entry.error = f"its start() raised {type(e).__name__}: {' '.join(str(e).split())[:200]}"
                log.error("plugin %s: %s", entry.name, entry.error)

    def entry(self, name: str) -> registry.Entry | None:
        return next((e for e in self.entries if e.name == name), None)

    def status(self, entry: registry.Entry) -> Status:
        if entry.error:
            return Status("failed", entry.error)
        if not entry.enabled:
            return Status("disabled", "not enabled: medbot hub enable " + entry.name if not entry.builtin else "disabled in hub.toml")
        if not entry.started:
            return Status("not_started", "medbot is not running it here")
        if entry.plugin.check is None:
            return Status("live")
        try:
            got = entry.plugin.check(entry.ctx, entry.state)
            return got if isinstance(got, Status) else Status("unavailable", "its check() did not answer a Status")
        except Exception as e:
            return Status("unavailable", f"its check() raised {type(e).__name__}")

    def secret(self, entry: registry.Entry, name: str) -> str | None:
        """A declared secret: the environment first, then the macOS keychain (service = the name)."""
        if name not in entry.plugin.secrets:
            raise Refused(f"{entry.name} did not declare the secret {name}")
        value = os.environ.get(name)
        if value:
            return value
        if sys.platform != "darwin" or os.environ.get("MEDBOT_HUB_NO_KEYCHAIN"):
            return None
        try:
            got = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", name, "-w"], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if got.returncode != 0:
            return None
        return got.stdout.strip() or None

    def tools(self, started_only: bool = True) -> list[tuple[registry.Entry, Tool]]:
        return [(e, t) for e in self._live(started_only) for t in e.plugin.tools]

    def resources(self, started_only: bool = True) -> list[tuple[registry.Entry, Resource]]:
        return [(e, r) for e in self._live(started_only) for r in e.plugin.resources]

    def _live(self, started_only: bool) -> list[registry.Entry]:
        return [e for e in self.entries if e.ok and e.enabled and (e.started or not started_only)]

    def known_scopes(self) -> set[str]:
        """Every scope an installed plugin defines, enabled or not: a token may be made before its plugin is on."""
        return {s for e in self.entries if e.ok for s in e.plugin.scopes}

    # --- calls ----------------------------------------------------------------

    def authorize(self, principal: Principal | None, scope: str, robot: bool) -> Principal:
        if principal is None:
            raise Refused("no valid token")
        if not principal.allows(scope):
            raise Refused(f"needs scope {scope}")
        if robot and not principal.on_robot(self.config.robot_id):
            raise Refused(f"this token has no grant for the robot {self.config.robot_id}")
        return principal

    def find(self, tool_id: str) -> tuple[registry.Entry, Tool]:
        for entry, tool in self.tools():
            if tool.id == tool_id:
                return entry, tool
        raise Unavailable(f"no tool '{tool_id}' is offered: it does not exist, or its plugin is not enabled")

    def call(self, tool_id: str, principal: Principal | None, args: Any = None, face: str = "python", session: str | None = None) -> BaseModel:
        """Run a tool for a caller. Raises Refused, Unavailable, Invalid (pydantic ValidationError), or Failed."""
        entry, tool = self.find(tool_id)
        principal = self.authorize(principal, tool.scope, tool.robot)
        model, out = tool.models()
        if not isinstance(args, model):
            args = model.model_validate(args or {})
        self.note_use(principal, face)
        c = Call(entry.ctx, principal, face, session or f"{face}-{principal.actor_id}", entry.state)
        return self._run(tool.id, out, lambda: tool.run(c, args) if entry.takes_input[tool.id] else tool.run(c))

    def read(self, entry_name: str, resource_name: str, principal: Principal | None, face: str = "python", session: str | None = None) -> BaseModel:
        for entry, res in self.resources():
            if entry.name == entry_name and res.name == resource_name:
                principal = self.authorize(principal, res.scope, res.robot)
                self.note_use(principal, face)
                c = Call(entry.ctx, principal, face, session or f"{face}-{principal.actor_id}", entry.state)
                return self._run(f"{entry_name}/{resource_name}", res.model(), lambda: res.read(c))
        raise Unavailable(f"no resource medbot://{entry_name}/{resource_name}")

    @staticmethod
    def _run(what: str, out: type[BaseModel], run) -> BaseModel:
        try:
            result = run()
        except (Refused, Unavailable, ValidationError, Failed):
            raise
        except ValueError as e:  # a plugin's own "your input is wrong"
            raise Failed(f"{what}: {' '.join(str(e).split())[:200]}") from None
        except Exception as e:
            log.exception("%s raised", what)
            raise Failed(f"{what} failed: {type(e).__name__}") from None
        try:
            return result if isinstance(result, out) else out.model_validate(result)
        except ValidationError:
            log.error("%s answered something that is not its output model", what)
            raise Failed(f"{what} answered something that is not its output") from None

    def note_use(self, principal: Principal, face: str) -> None:
        """access.token_used, once per token and face in this process."""
        if principal.role == "system" or (principal.token_id, face) in self._used:
            return
        self._used.add((principal.token_id, face))
        try:
            self.emit("access.token_used", {"token_id": principal.actor_id, "role": principal.role, "face": face}, principal, face, f"{face}-{principal.actor_id}")
        except Exception as e:
            log.error("cannot write access.token_used: %s", e)

    # --- events ---------------------------------------------------------------

    def use_map(self, store, floor_map, cloud):
        self._store = store
        self.services.update(store=store, floor_map=floor_map, cloud=cloud)
        if self._mission_from_map:
            self.config.mission_id = store.path.parent.name
            for entry in self.entries:
                if entry.ctx:
                    entry.ctx.mission_id = self.config.mission_id

    def store(self):
        if self._store is None:
            from ..incidents.store import Store  # the same log as the panel's

            self._store = Store(self.data_dir)
        return self._store

    def emit(self, kind: str, data: dict, principal: Principal | None, face: str, session: str, *, correlation_id: str | None = None,
             revision: int | None = None, outcome: str | None = "ok", observed_at: str | None = None, model: str | None = None,
             prompt: str | None = None) -> Envelope:  # fmt: skip
        """Write one event to the local log. Raises ValueError for bad data, Unavailable when the disk refuses."""
        p = principal or Principal.system()
        with self._lock:
            self._seqs[session] = seq = self._seqs.get(session, 0) + 1
        env = Envelope.model_validate({
            "event_id": "ev_" + ulid(), "mission_id": self.config.mission_id, "robot_id": self.config.robot_id, "kind": kind,
            "actor": {"role": p.role, "id": p.actor_id}, "source": {"face": face, "session": session, "seq": seq},
            "correlation_id": correlation_id, "revision": revision, "observed_at": observed_at or utc_ms(), "outcome": outcome,
            "run": self.config.run, "versions": {"software": self.software, "model": model, "prompt": prompt}, "data": data,
        })  # fmt: skip
        try:
            line = self.store().append_event(*env.to_store())
        except OSError as e:
            raise Unavailable(f"the mission log cannot be written: {e.strerror or type(e).__name__}") from None
        env.seq, env.recorded_at = line["seq"], line["ts"]
        return env

    def events(self, after: int = 0, limit: int = 100, kind_prefix: str | None = None) -> tuple[list[Envelope], int]:
        lines, last = self.store().events_after(after)
        out = []
        for line in lines:
            if kind_prefix and not str(line.get("kind", "")).startswith(kind_prefix):
                continue
            out.append(from_store(line, self.config.mission_id, self.config.robot_id))
            if len(out) >= limit:
                break
        return out, last

    # --- what is installed ------------------------------------------------------

    def describe(self, check: bool = True) -> list[dict]:
        """Every installed plugin, for /hub, 'hub list' and the hub.plugins tool."""
        out = []
        for e in self.entries:
            p: Plugin | None = e.plugin
            st = self.status(e) if check else Status("unknown")
            out.append({
                "name": e.name, "package": e.dist or "", "builtin": e.builtin, "enabled": e.enabled, "state": st.state, "reason": st.reason,
                "version": p.version if p else "", "summary": p.summary if p else "", "issue": p.issue if p else None, "owner": p.owner if p else "",
                "tools": [{"id": t.id, "mcp": t.mcp_name, "http": f"POST /api/v1/{e.name}/{t.verb}", "scope": t.scope, "robot": t.robot, "summary": t.summary} for t in (p.tools if p else [])],
                "resources": [{"uri": f"medbot://{e.name}/{r.name}", "http": f"GET /api/v1/{e.name}/{r.name}", "scope": r.scope, "robot": r.robot, "summary": r.summary} for r in (p.resources if p else [])],
                "scopes": dict(p.scopes) if p else {}, "events": list(p.events) if p else [], "secrets": list(p.secrets) if p else [],
                "planned": list(p.planned) if p else [],
            })  # fmt: skip
        return out
