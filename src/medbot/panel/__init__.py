"""The operator panel's wiring: the page at /panel, the point cloud, and the two packages behind it.

docs/panel/CONTRACTS.md §3 is what this file is built against. The panel is
a simulation and a viewer: nothing here imports medbot.drive or medbot.lite3,
and nothing here can move the robot.
"""

from __future__ import annotations

import atexit
import json
import logging
import math
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse

from .. import incidents, twin
from ..mapfile import beside

log = logging.getLogger("medbot.panel")

STATIC = Path(__file__).parent.parent / "static"
CLOUD_SCHEMA = "medbot.cloud/1"
MAX_POINTS = 2_000_000  # the viewer's budget, CONTRACTS.md §2
POINT_BYTES = 9  # x, y, z as uint16, then red, green, blue as uint8
# As the other map routes: no other page may embed the cloud.
PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}


def _no_event(kind: str, data: dict) -> None:
    """ctx.emit until incidents sets it: the event goes nowhere."""


def _no_access_point() -> tuple[float, float] | None:
    return None


@dataclass
class PanelContext:
    """What create_app hands to the panel's packages. One for each app; tests find it at app.state.panel.

    Each of 'shutdown' runs when the server stops, also after a 'startup'
    that failed: make them safe to call on something that never started.
    """

    guard: Callable[[Request], None]  # raises 403; call it first in every route
    trusted: Callable[[Any], bool]  # for WebSockets: trusted(ws.headers)
    floor_map: dict | None  # app.load_map()'s result, None without --map
    map_file: Path | None
    data_dir: Path  # --data-dir, default ~/medbot-data/missions. It may not exist yet: who writes there makes it
    startup: list[Callable[[], Awaitable[None]]] = field(default_factory=list)  # run in create_app's lifespan
    shutdown: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    emit: Callable[[str, dict], None] = _no_event  # append to the mission log; a no-op until incidents sets it
    access_point: Callable[[], tuple[float, float] | None] = _no_access_point  # where the Access point tag is; None until incidents sets it
    blocked: Callable[[], list[tuple[float, float]]] = list  # where the Blocked path tags in force are; none until incidents sets it
    sim_people: Callable[[], list[tuple[float, float]]] = list  # where the Person (simulation) tags are, for the simulated search
    report_find: Callable[[dict], dict | None] = lambda find: None  # a search's find {x, y, radius, note} as an Injured person incident; set by incidents
    lead_rules: Any = None  # the lead to safety's numbers (lead/machine.py LeadRules) from the command line; None: the defaults
    # The map can change while medbot runs: a scan from the phone (medbot.phonescan) makes a new one. Each part
    # that holds something of the map puts its reload into on_map (the cloud, the model, the mesh, the twin), and
    # what holds the model into on_model too: the model is made after the map, a few seconds later.
    map_version: int = 0  # 0: the map medbot started with; one more for each new map
    model_rev: int = 0  # one more each time the model beside the map may have changed
    on_map: list[Callable[[], None]] = field(default_factory=list)
    on_model: list[Callable[[], None]] = field(default_factory=list)

    def use_map(self, map_file: Path, floor_map: dict) -> None:
        """Make map_file the panel's map: every part reloads. A part that fails keeps nothing of the old map and logs why."""
        self.map_file, self.floor_map = map_file, floor_map
        self.map_version += 1
        self.model_rev += 1
        self._run(self.on_map, "map")

    def model_changed(self) -> None:
        """The model beside the map was made (or made again): what shows it reloads."""
        self.model_rev += 1
        self._run(self.on_model, "model")

    def _run(self, hooks: list[Callable[[], None]], what: str) -> None:
        for hook in hooks:
            try:
                hook()
            except Exception:  # noqa: BLE001  one part that cannot take the new map must not keep the others from it
                log.exception("the panel could not take the new %s (%s)", what, getattr(hook, "__qualname__", hook))
    session_allowed: Callable[[WebSocket], bool] | None = None
    control_grant: Callable[[Request | WebSocket], str | None] | None = None
    exercise_finished: Callable[[], bool] = lambda: False
    # Why the panel shows or drives the real robot now ("medbot drives the real robot through the watchdog (--relay)"),
    # or None: the panel shows the simulation. create_app sets it; what changes the panel's map refuses while it says why.
    real_robot: Callable[[], str | None] = lambda: None


def scratch_data_dir() -> Path:
    """A data folder for an app made with no data_dir: a test, or a script.

    Not ~/medbot-data/missions: a test run must not write into the real
    mission log. It is removed when the process ends.
    """
    path = Path(tempfile.mkdtemp(prefix="medbot-missions-"))
    atexit.register(shutil.rmtree, path, True)
    return path


def load_cloud(map_file: Path) -> dict | None:
    """Read the point cloud's facts from '<map yaml stem>.cloud.json' beside the map file.

    None when that file is not there: the cloud is optional. Else the JSON
    as written, plus "file": the path of the points. Raises ValueError that
    says what is wrong, so a bad cloud stops medbot at the start as a bad
    map does, and not later with a broken picture in the viewer.
    """
    path = map_file.with_name(map_file.stem + ".cloud.json")
    if not path.exists():
        return None
    try:
        meta = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ValueError(f"{path}: cannot read the cloud file: {' '.join(str(e).split())}") from None
    if not isinstance(meta, dict) or meta.get("schema") != CLOUD_SCHEMA:
        raise ValueError(f"{path}: 'schema' must be \"{CLOUD_SCHEMA}\"")

    def is_whole(v) -> bool:
        return isinstance(v, int) and not isinstance(v, bool)

    def is_number(v) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

    count = meta.get("count")
    if not is_whole(count) or not 0 <= count <= MAX_POINTS:
        raise ValueError(f"{path}: 'count' must be a whole number from 0 to {MAX_POINTS:,}")
    # The viewer turns each stored value into metres with these two.
    for key in ("min", "max"):
        v = meta.get(key)
        if not isinstance(v, list) or len(v) != 3 or not all(is_number(n) for n in v):
            raise ValueError(f"{path}: '{key}' must be [x, y, z] in metres")
    if any(lo > hi for lo, hi in zip(meta["min"], meta["max"])):
        raise ValueError(f"{path}: 'min' must not be above 'max'")
    # The viewer draws a prefix up to each of these, so each must be inside the file and in order.
    ranges = meta.get("ranges")
    if ranges is not None:
        ends = [ranges.get(k) for k in ("coarse", "medium", "below_ceiling")] if isinstance(ranges, dict) else [None]
        if not all(is_whole(n) for n in ends) or ends != sorted(ends) or ends[0] < 0 or ends[-1] > count:
            raise ValueError(f"{path}: 'ranges' must be coarse <= medium <= below_ceiling <= count")
    if not isinstance(meta.get("points"), str):
        raise ValueError(f"{path}: 'points' must name the points file")
    points = beside(path, meta["points"], "the points file")  # served by /api/map/points and the fleet's points
    try:
        size = points.stat().st_size
    except OSError as e:
        raise ValueError(f"{path}: cannot read the points file {points}: {e.strerror}") from None
    if size != count * POINT_BYTES:
        raise ValueError(f"{path}: {points.name} has {size:,} bytes; {count:,} points take {count * POINT_BYTES:,} ({POINT_BYTES} for each)")
    return meta | {"file": points}


def mount_panel(app: FastAPI, ctx: PanelContext, *, simulated_fleet: bool = False) -> None:
    """Add the panel to the app: its two packages, the page and the cloud. Raises ValueError on a bad cloud."""
    app.state.panel = ctx
    incidents.mount(app, ctx)  # sets ctx.emit and ctx.access_point
    twin.mount(app, ctx)
    from .. import places; places.mount(app, ctx, simulated_routes=simulated_fleet)  # noqa: E702
    from . import planfloor; planfloor.mount(app, ctx)  # noqa: E702  the floor from the building plan, not scanned: a layer, information only
    from .. import areas; areas.mount(app, ctx)  # noqa: E702  the rooms and zones of the floor, as data: names where a point is
    from . import mesh; mesh.mount(app, ctx)  # noqa: E702  the solid model beside the map (panel/mesh.py)
    from . import model; model.mount(app, ctx)  # noqa: E702  the clean model beside the map (panel/model.py)
    from .. import floors; floors.mount(app, ctx)  # noqa: E702  the building's other floors: one shown at a time (medbot/floors.py)
    held = {"cloud": load_cloud(ctx.map_file) if ctx.map_file else None}

    def new_map() -> None:
        held["cloud"] = None  # first: a cloud that cannot be read must not stay as the old map's
        held["cloud"] = load_cloud(ctx.map_file) if ctx.map_file else None

    ctx.on_map.append(new_map)

    @app.get("/panel")
    async def panel_page(request: Request, site: str = "cerber") -> FileResponse:
        ctx.guard(request)
        fleet = getattr(app.state, "fleet", None)
        if fleet is not None:
            fleet.require_robot(request, site)
        elif site != "cerber":
            raise HTTPException(404, "Site planning requires a fleet workspace")
        page = "index.html" if site == "cerber" else "site.html"
        return FileResponse(STATIC / "panel" / page, headers={"Cache-Control": "no-store"})

    @app.get("/api/map/cloud")
    async def cloud_facts(request: Request) -> JSONResponse:
        ctx.guard(request)
        cloud = held["cloud"]
        facts = None if cloud is None else {k: v for k, v in cloud.items() if k != "file"} | {"points": "/api/map/points"}
        return JSONResponse({"cloud": facts}, headers=PRIVATE)

    @app.get("/api/map/points")
    async def cloud_points(request: Request) -> FileResponse:
        """count x 3 uint16 (x, y, z), then count x 3 uint8 (red, green, blue), little-endian, no header."""
        ctx.guard(request)
        cloud = held["cloud"]
        if cloud is None:
            raise HTTPException(404, "no point cloud: make one with scripts/scan-to-map.py --cloud")
        # Not under /static: this route has the guard.
        return FileResponse(cloud["file"], media_type="application/octet-stream", headers=PRIVATE)
