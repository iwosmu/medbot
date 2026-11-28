"""Run a plugin's tool in a test, with no medbot server: run_tool(plugin, "research.venue", {...}).

The caller is the system (every scope). Events go to a list, returned with the answer.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any

from .api import Call, Plugin, PluginContext
from .grants import Principal


def context(plugin: Plugin, settings: dict | None = None, secrets: dict | None = None, folder: Path | None = None) -> tuple[PluginContext, list]:
    events: list[tuple[str, dict]] = []
    values = {k: (settings or {}).get(k, s.default) for k, s in plugin.settings.items()}

    def secret(name: str) -> str | None:
        if name not in plugin.secrets:
            raise KeyError(f"{plugin.name} did not declare the secret {name}")
        return (secrets or {}).get(name)

    def emit(kind, data, principal, face, session, **envelope):
        events.append((kind, data))
        return {"kind": kind, "data": data}

    ctx = PluginContext(plugin.name, values, folder or Path(tempfile.mkdtemp(prefix=f"medbot-{plugin.name}-")), "m-test", "robot-test",
                        logging.getLogger(f"medbot.hub.{plugin.name}"), {}, secret, emit, frozenset(plugin.events))  # fmt: skip
    return ctx, events


def run_tool(plugin: Plugin, tool_id: str, args: dict | None = None, settings: dict | None = None, secrets: dict | None = None) -> tuple[Any, list]:
    """(the tool's answer, the events it wrote)."""
    ctx, events = context(plugin, settings, secrets)
    state = plugin.start(ctx) if plugin.start else None
    tool = next(t for t in plugin.tools if t.id == tool_id)
    model, out = tool.models()
    call = Call(ctx, Principal.system(), "python", "test", state)
    import inspect

    answer = tool.run(call, model.model_validate(args or {})) if len(inspect.signature(tool.run).parameters) > 1 else tool.run(call)
    return out.model_validate(answer) if not isinstance(answer, out) else answer, events
