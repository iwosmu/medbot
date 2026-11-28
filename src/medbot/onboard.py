"""The robot's own watchdog (onboard/medbot_watchdog.py), loaded as a module.

The watchdog is one file for the robot's Python, outside the package. The
simulations run that file, not a copy of its logic: medbot.sim puts it on a
flat floor or in a space, and the twin (medbot.twin.recovery) puts it in the
panel's simulation. Each gets the watchdog's clock and socket from its
caller, so nothing it loads here waits or sends.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
WATCHDOG = ROOT / "onboard" / "medbot_watchdog.py"


def load_watchdog() -> ModuleType:
    """A new module of onboard/medbot_watchdog.py, its own: a caller may redirect its log without touching another's."""
    spec = importlib.util.spec_from_file_location("medbot_watchdog", WATCHDOG)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load the watchdog from {WATCHDOG}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
