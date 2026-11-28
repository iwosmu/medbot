"""<data-dir>/hub.toml: the mission and robot ids, the run type, which plugins are on, and their settings."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FILE = "hub.toml"
RUNS = ("stand_in", "staged_hardware", "replay")


@dataclass
class HubConfig:
    path: Path
    mission_id: str  # "" = the panel's mission folder
    robot_id: str = "robot-a"
    run: str = "stand_in"
    enabled: list[str] = field(default_factory=list)  # installed plugins that are not built in start disabled
    disabled: list[str] = field(default_factory=list)  # built-ins start enabled
    plugins: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, data_dir: Path) -> HubConfig:
        """Read hub.toml; with none, the defaults (nothing is written: only 'medbot hub enable|disable' writes it).

        An empty mission_id means: the hub takes the panel's mission folder (one for each map) as the mission.
        Raises ValueError for a file that cannot be used.
        """
        path = Path(data_dir) / FILE
        if not path.exists():
            return cls(path, "")
        try:
            raw = tomllib.loads(path.read_text())
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
            raise ValueError(f"{path}: {e}") from None
        hub = raw.get("hub", {})
        plugins = raw.get("plugins", {})
        config = cls(
            path, str(hub.get("mission_id") or ""), str(hub.get("robot_id", "robot-a")), str(hub.get("run", "stand_in")),
            [str(n) for n in hub.get("enabled", [])], [str(n) for n in hub.get("disabled", [])],
            {str(k): dict(v) for k, v in plugins.items() if isinstance(v, dict)},
        )  # fmt: skip
        if config.run not in RUNS:
            raise ValueError(f"{path}: run must be one of {', '.join(RUNS)}")
        return config

    def is_enabled(self, name: str, builtin: bool) -> bool:
        return name not in self.disabled if builtin else name in self.enabled

    def set_enabled(self, name: str, builtin: bool, on: bool) -> None:
        self.enabled = [n for n in self.enabled if n != name]
        self.disabled = [n for n in self.disabled if n != name]
        if builtin and not on:
            self.disabled.append(name)
        elif not builtin and on:
            self.enabled.append(name)

    def save(self) -> None:
        def value(v: Any) -> str:
            if isinstance(v, bool):
                return "true" if v else "false"
            if isinstance(v, (int, float)):
                return repr(v)
            if isinstance(v, (list, tuple)):
                return "[" + ", ".join(value(i) for i in v) + "]"
            return json.dumps(str(v), ensure_ascii=False)  # a JSON string is a TOML basic string

        lines = ["# medbot hub: docs/ARCHITECTURE.md §5. medbot reads it at start.", "[hub]"]
        for key in ("mission_id", "robot_id", "run", "enabled", "disabled"):
            if key == "mission_id" and not self.mission_id:
                continue  # the panel's mission folder names the mission
            lines.append(f"{key} = {value(getattr(self, key))}")
        for name, settings in sorted(self.plugins.items()):
            lines += ["", f"[plugins.{name}]"] + [f"{k} = {value(v)}" for k, v in settings.items()]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\n".join(lines) + "\n")
