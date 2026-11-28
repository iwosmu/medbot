"""Read-only map and scan assets for the fleet's location selector."""

import gzip
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from .fleet import PRIMARY
from .fleet_sites import SITES
from .panel import PRIVATE, load_cloud
from .panel.mesh import load_mesh
from .panel.model import load_model


@dataclass
class Scan:
    floor: dict
    cells_gz: bytes
    cloud: dict | None
    mesh: dict | None
    model: dict | None


def _public(facts: dict | None, **links) -> dict | None:
    if facts is None:
        return None
    public = {key: value for key, value in facts.items() if key != "file"}
    if isinstance(public.get("source"), str):
        public["source"] = Path(public["source"].replace("\\", "/")).name
    return public | links


def mount_scans(
    app: FastAPI,
    guard: Callable[[Request], None],
    map_file: Path | None = None,
    maps_dir: Path | None = None,
) -> Callable[[str], tuple[dict | None, bool]]:
    from .app import load_map

    @cache
    def load(path: Path) -> Scan:
        floor = load_map(path)
        cells = gzip.compress(floor.pop("cells"), compresslevel=6)
        floor.pop("file")
        return Scan(floor, cells, load_cloud(path), load_mesh(path), load_model(path))

    scans: dict[str, tuple[Scan | None, bool]] = {}
    for robot_id in SITES:
        if robot_id == PRIMARY and map_file is not None:
            scans[robot_id] = load(map_file), False
        elif maps_dir and (site_map := maps_dir / robot_id / "space.yaml").is_file():
            scans[robot_id] = load(site_map), False
        elif maps_dir and (shared := maps_dir / "reference" / "space.yaml").is_file():
            scans[robot_id] = load(shared), True
        else:
            scans[robot_id] = None, False

    def lookup(request: Request, robot_id: str) -> tuple[Scan | None, bool]:
        guard(request)
        if robot_id not in scans:
            raise HTTPException(404, "Unknown robot")
        return scans[robot_id]

    @app.get("/api/fleet/{robot_id}/scan")
    async def scan_manifest(request: Request, robot_id: str) -> JSONResponse:
        scan, reference = lookup(request, robot_id)
        base = f"/api/fleet/{robot_id}/scan"
        return JSONResponse(
            {
                "map": scan.floor | {"cells": f"{base}/cells"} if scan else None,
                "cloud": _public(scan.cloud, points=f"{base}/points") if scan else None,
                "model": _public(scan.model) if scan else None,
                "mesh": _public(scan.mesh, mesh=f"{base}/mesh.glb") if scan else None,
                "reference": reference,
            },
            headers=PRIVATE,
        )

    @app.get("/api/fleet/{robot_id}/scan/{asset}")
    async def scan_bytes(request: Request, robot_id: str, asset: str) -> Response:
        scan, _ = lookup(request, robot_id)
        if scan:
            if asset == "cells":
                return Response(
                    scan.cells_gz,
                    media_type="application/octet-stream",
                    headers=PRIVATE | {"Content-Encoding": "gzip"},
                )
            if asset == "points" and scan.cloud:
                return FileResponse(
                    scan.cloud["file"],
                    media_type="application/octet-stream",
                    headers=PRIVATE,
                )
            if asset == "mesh.glb" and scan.mesh:
                return FileResponse(
                    scan.mesh["file"], media_type="model/gltf-binary", headers=PRIVATE
                )
        raise HTTPException(404, "Scan asset unavailable")

    def simulation_floor(robot_id: str) -> tuple[dict | None, bool]:
        scan, reference = scans[robot_id]
        floor = scan.floor | {"cells": gzip.decompress(scan.cells_gz)} if scan else None
        return floor, reference

    return simulation_floor
