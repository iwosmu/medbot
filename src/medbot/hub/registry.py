"""Find the plugins (entry-point group medbot.capabilities) and check each manifest's rules.

A plugin that breaks a rule is failed, with the reason. medbot still starts,
and the other plugins work. docs/ARCHITECTURE.md §5 lists the rules.
"""

from __future__ import annotations

import inspect
import re
import tomllib
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

from .api import GROUP, Plugin, PluginContext

RESERVED = ("drive", "access", "hub")  # only built-ins may use these names, scopes and event families
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
VERB = re.compile(r"[a-z][a-z0-9_]{0,39}")
SCOPE_LEVEL = re.compile(r"[a-z][a-z0-9_]{0,39}")
SECRET_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
BUILTIN_DIST = "medbot"


@dataclass
class Entry:
    """One installed plugin: where it came from, its manifest (or why it failed), and its running state."""

    name: str
    value: str
    dist: str | None
    builtin: bool
    plugin: Plugin | None = None
    error: str | None = None
    enabled: bool = False
    started: bool = False
    state: Any = None
    ctx: PluginContext | None = None
    takes_input: dict[str, bool] | None = None  # tool id -> run() takes an input model

    @property
    def ok(self) -> bool:
        return self.plugin is not None and self.error is None


class _SourceBuiltin(EntryPoint):
    """An entry from this checkout's own package manifest in a source-only preview."""


def _distribution_name(point):
    if isinstance(point, _SourceBuiltin):
        return BUILTIN_DIST
    return getattr(getattr(point, "dist", None), "name", None)


def discover() -> list[EntryPoint]:
    points = list(entry_points(group=GROUP))
    if any(_distribution_name(point) == BUILTIN_DIST for point in points):
        return points
    manifest = Path(__file__).resolve().parents[3] / "pyproject.toml"
    if manifest.is_file():
        with manifest.open("rb") as source:
            project = tomllib.load(source).get("project", {})
        if project.get("name") == BUILTIN_DIST:
            points.extend(
                _SourceBuiltin(name, value, GROUP)
                for name, value in project.get("entry-points", {}).get(GROUP, {}).items()
                if value.startswith("medbot.hub.builtin.")
            )
    return points


def _short(e: BaseException) -> str:
    return " ".join(f"{type(e).__name__}: {e}".split())[:300]


def check_manifest(plugin: Plugin, builtin: bool) -> str | None:
    """The first rule the manifest breaks, as one sentence; None when it keeps them all."""
    name = plugin.name
    if not isinstance(name, str) or not NAME.fullmatch(name):
        return "its name must be lower case letters, digits and _, starting with a letter"
    if not builtin and name in RESERVED:
        return f"the name '{name}' is reserved for medbot's own plugins"
    for scope in plugin.scopes:
        cap, _, level = str(scope).partition(":")
        if not SCOPE_LEVEL.fullmatch(level) or not NAME.fullmatch(cap):
            return f"the scope '{scope}' must be '<capability>:<level>'"
        if not builtin and cap != name:
            return f"the scope '{scope}' is outside its own namespace '{name}:'"
    for kind in plugin.events:
        if not builtin and not str(kind).startswith(name + "."):
            return f"the event '{kind}' is outside its own family '{name}.'"
    for secret in plugin.secrets:
        if not SECRET_NAME.fullmatch(str(secret)):
            return f"the secret name '{secret}' must be upper case, like TAVILY_API_KEY"
    seen = set()
    for tool in plugin.tools:
        family, _, verb = str(tool.id).partition(".")
        if family != name or not VERB.fullmatch(verb):
            if not builtin and family in RESERVED:
                return f"a plugin may not define the tool '{tool.id}': '{family}' is medbot's own"
            return f"the tool '{tool.id}' must be '{name}.<verb>'"
        if tool.id in seen:
            return f"the tool '{tool.id}' is declared twice"
        seen.add(tool.id)
        if not tool.scope and not builtin:
            return f"the tool '{tool.id}' needs a scope"
        if tool.scope and tool.scope not in plugin.scopes:
            return f"the tool '{tool.id}' uses the scope '{tool.scope}', which this plugin does not define"
        try:
            tool.models()
        except TypeError as e:
            return f"the tool '{tool.id}': {e}"
    for res in plugin.resources:
        if not VERB.fullmatch(str(res.name)):
            return f"the resource '{res.name}' must be lower case"
        if (not res.scope and not builtin) or (res.scope and res.scope not in plugin.scopes):
            return f"the resource '{res.name}' needs a scope this plugin defines"
        try:
            res.model()
        except TypeError as e:
            return f"the resource '{res.name}': {e}"
    for fn in (plugin.start, plugin.check):
        if fn is not None and not callable(fn):
            return "start and check must be functions"
    return None


def load(points: list[EntryPoint], enabled) -> list[Entry]:
    """Import each entry point and check its manifest. enabled(name, builtin) -> bool. Never raises."""
    entries: list[Entry] = []
    names: set[str] = set()
    # Built-ins first: a plugin from elsewhere cannot take a built-in's name.
    for ep in sorted(points, key=lambda ep: (_distribution_name(ep) != BUILTIN_DIST, ep.name)):
        dist = _distribution_name(ep)
        entry = Entry(ep.name, ep.value, dist, builtin=dist == BUILTIN_DIST)
        entries.append(entry)
        entry.enabled = bool(enabled(ep.name, entry.builtin))
        try:
            obj = ep.load()
        except BaseException as e:  # an import that fails in any way, even SystemExit, fails this plugin only
            if isinstance(e, KeyboardInterrupt):
                raise
            entry.error = f"it does not import: {_short(e)}"
            continue
        if not isinstance(obj, Plugin):
            entry.error = f"its entry point names a {type(obj).__name__}, not a medbot.hub.api.Plugin"
            continue
        if obj.name != ep.name:
            entry.error = f"its entry point is '{ep.name}' but its manifest says '{obj.name}'"
            continue
        if obj.name in names:
            entry.error = f"another plugin is already called '{obj.name}'"
            continue
        try:
            why = check_manifest(obj, entry.builtin)
        except Exception as e:
            why = f"its manifest cannot be read: {_short(e)}"
        if why:
            entry.error = why
            continue
        entry.plugin = obj
        entry.takes_input = {t.id: len(inspect.signature(t.run).parameters) > 1 for t in obj.tools}
        names.add(obj.name)
    return entries
