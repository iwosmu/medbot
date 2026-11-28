"""Opt-in short drill recordings, stored privately on the gateway."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import stat
import tempfile
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

MAX_BYTES = 12 * 1024 * 1024
TOTAL_BYTES = 128 * 1024 * 1024
MAX_FILES = 100
TTL_SECONDS = 24 * 3600
UPLOAD_SECONDS = 60
ROBOT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
CLIP = re.compile(r"[a-f0-9]{32}\Z")
log = logging.getLogger(__name__)


class CameraSample(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    duration_ms: int = Field(ge=100, le=30000)
    frame_count: int = Field(ge=0, le=10000)
    width: int | None = Field(default=None, ge=1, le=16384)
    height: int | None = Field(default=None, ge=1, le=16384)


def _private_dir(path: Path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = path.lstat().st_mode
    if not stat.S_ISDIR(mode) or mode & 0o077:
        raise OSError("Clip directory must be private")


def _describe(path: Path):
    info = path.stat()
    expires = datetime.fromtimestamp(info.st_mtime + TTL_SECONDS, UTC)
    return {
        "clip_id": path.stem,
        "robot_id": path.parent.name,
        "bytes": info.st_size,
        "url": f"/api/fleet/{path.parent.name}/clips/{path.stem}",
        "expires_at": expires.isoformat(),
    }


class ClipStore:
    def __init__(self, directory: str | None):
        self.root = Path(directory).expanduser() if directory else None
        self.upload = asyncio.Lock()

    def prepare(self, robot: str):
        if self.root is None:
            raise HTTPException(503, "Drill video recording is disabled.")
        if not ROBOT.fullmatch(robot):
            raise HTTPException(404, "Unknown robot.")
        _private_dir(self.root)
        folder = self.root / robot
        _private_dir(folder)
        return folder

    def prune(self):
        if self.root is None or not self.root.exists():
            return
        _private_dir(self.root)
        now = time.time()
        for folder in self.root.iterdir():
            if (
                not ROBOT.fullmatch(folder.name)
                or folder.is_symlink()
                or not folder.is_dir()
            ):
                continue
            for path in folder.iterdir():
                if path.is_symlink() or not path.is_file():
                    continue
                age = now - path.stat().st_mtime
                if (
                    path.suffix == ".webm"
                    and CLIP.fullmatch(path.stem)
                    and age >= TTL_SECONDS
                ) or (path.suffix == ".part" and age > UPLOAD_SECONDS * 2):
                    path.unlink(missing_ok=True)

    def begin_upload(self, robot: str, expected: int | None):
        folder = self.prepare(robot)
        self.prune()
        sizes = [
            p.stat().st_size
            for p in self.root.glob("*/*.webm")
            if p.is_file() and not p.is_symlink()
        ]
        if (
            len(sizes) >= MAX_FILES
            or sum(sizes) + (expected or MAX_BYTES) > TOTAL_BYTES
        ):
            raise HTTPException(507, "Drill recording storage is full.")
        fd, path = tempfile.mkstemp(suffix=".part", dir=folder)
        return os.fdopen(fd, "wb"), Path(path), min(MAX_BYTES, TOTAL_BYTES - sum(sizes))

    def list_clips(self, robot: str):
        folder = self.prepare(robot)
        self.prune()
        clips = [
            _describe(p)
            for p in folder.glob("*.webm")
            if CLIP.fullmatch(p.stem) and not p.is_symlink() and p.is_file()
        ]
        return sorted(clips, key=lambda clip: clip["expires_at"], reverse=True)

    def get_clip(self, robot: str, clip_id: str):
        if not CLIP.fullmatch(clip_id):
            raise HTTPException(404, "No such clip.")
        folder = self.prepare(robot)
        path = folder / f"{clip_id}.webm"
        if (
            path.is_symlink()
            or not path.is_file()
            or time.time() - path.stat().st_mtime >= TTL_SECONDS
        ):
            raise HTTPException(404, "No such clip.")
        return path


def mount_clips(app: FastAPI, fleet):
    """Mount private media endpoints after the app has defined its primary lifespan."""
    store = ClipStore(os.getenv("MEDBOT_CLIPS_DIR"))
    original_lifespan = app.router.lifespan_context

    async def maintenance():
        while True:
            try:
                await asyncio.to_thread(store.prune)
            except OSError:
                log.warning("Drill video retention sweep failed")
            await asyncio.sleep(60)

    @asynccontextmanager
    async def lifespan(application):
        async with original_lifespan(application) as state:
            janitor = asyncio.create_task(maintenance()) if store.root else None
            try:
                yield state
            finally:
                if janitor:
                    janitor.cancel()
                    await asyncio.gather(janitor, return_exceptions=True)

    app.router.lifespan_context = lifespan

    def grant_for(request, robot_id):
        fleet.require_robot(request, robot_id)
        token = fleet.auth.robot_grant(request, robot_id)
        if not token:
            raise HTTPException(403, "Verify this robot connection.")
        return token

    def version(token):
        # A comparison value for the browser, never a credential.
        return hashlib.sha256(token.encode()).hexdigest()

    def recheck(request, robot_id, token):
        if fleet.auth.robot_grant(request, robot_id) != token:
            raise HTTPException(403, "Robot grant expired or changed.")

    recent_sample = {}

    @app.post("/api/fleet/{robot_id}/camera/metrics", status_code=204)
    async def sample_camera(robot_id: str, request: Request, sample: CameraSample):
        grant_for(request, robot_id)
        now = time.monotonic()
        last = recent_sample.get(robot_id)
        if last is not None and now - last < 1:
            raise HTTPException(429, "Camera samples are accepted once per second.")
        recent_sample[robot_id] = now
        fleet.emit(
            robot_id,
            "camera_stream_sample",
            source="operator_browser",
            **sample.model_dump(),
        )

    @app.post("/api/fleet/{robot_id}/clips", status_code=201)
    async def save_clip(
        robot_id: str,
        request: Request,
        consent: bool = False,
        width: int | None = Query(None, gt=0, le=16384),
        height: int | None = Query(None, gt=0, le=16384),
        frame_count: int | None = Query(None, ge=0, le=1_000_000),
        duration_ms: int | None = Query(None, gt=0, le=300_000),
    ):
        token = grant_for(request, robot_id)
        expected_grant = request.headers.get("x-medbot-clip-grant")
        if expected_grant is not None and not hmac.compare_digest(
            expected_grant.encode(), version(token).encode()
        ):
            raise HTTPException(403, "Robot grant changed since recording began.")
        if not consent:
            raise HTTPException(
                400, "Explicit consent for this drill recording is required."
            )
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "video/webm"
        ):
            raise HTTPException(415, "Send a WebM recording.")
        length = request.headers.get("content-length")
        try:
            expected = int(length) if length else None
        except ValueError:
            raise HTTPException(400, "Invalid recording size.") from None
        if expected is not None and not 1 <= expected <= MAX_BYTES:
            raise HTTPException(413, "Recording size is outside the limit.")
        if store.upload.locked():
            raise HTTPException(429, "Another recording is being saved.")
        async with store.upload:
            path = None
            try:
                file, path, limit = await asyncio.to_thread(
                    store.begin_upload, robot_id, expected
                )
                size = 0
                header = bytearray()
                with file:
                    async with asyncio.timeout(UPLOAD_SECONDS):
                        async for chunk in request.stream():
                            recheck(request, robot_id, token)
                            size += len(chunk)
                            if size > limit:
                                raise HTTPException(
                                    413, "Recording exceeds the size limit."
                                )
                            if len(header) < 4096:
                                header.extend(chunk[: 4096 - len(header)])
                            if chunk:
                                await asyncio.to_thread(file.write, chunk)
                    if (
                        not header.startswith(b"\x1a\x45\xdf\xa3")
                        or b"\x42\x82\x84webm" not in header
                    ):
                        raise HTTPException(415, "Missing WebM container header.")
                    if expected is not None and size != expected:
                        raise HTTPException(400, "Incomplete recording.")
                    await asyncio.to_thread(file.flush)
                    await asyncio.to_thread(os.fsync, file.fileno())
                recheck(request, robot_id, token)
                clip_id = uuid4().hex
                target = path.with_name(f"{clip_id}.webm")
                path.replace(target)
                fleet.emit(
                    robot_id,
                    "camera_clip_saved",
                    correlation_id=clip_id,
                    width=width,
                    height=height,
                    frame_count=frame_count,
                    duration_ms=duration_ms,
                )
                return _describe(target)
            except TimeoutError:
                raise HTTPException(408, "Recording upload timed out.") from None
            except OSError:
                raise HTTPException(
                    503, "Private recording storage unavailable."
                ) from None
            finally:
                if path:
                    path.unlink(missing_ok=True)

    @app.get("/api/fleet/{robot_id}/clips")
    async def recent_clips(robot_id: str, request: Request):
        token = grant_for(request, robot_id)
        try:
            clips = await asyncio.to_thread(store.list_clips, robot_id)
        except OSError:
            raise HTTPException(503, "Private recording storage unavailable.") from None
        recheck(request, robot_id, token)
        return JSONResponse(
            {"clips": clips},
            headers={
                "X-MedBot-Clip-Grant": version(token),
                "Cache-Control": "private, no-store",
            },
        )

    @app.get("/api/fleet/{robot_id}/clips/{clip_id}")
    async def read_clip(robot_id: str, clip_id: str, request: Request):
        token = grant_for(request, robot_id)
        try:
            path = await asyncio.to_thread(store.get_clip, robot_id, clip_id)
        except OSError:
            raise HTTPException(503, "Private recording storage unavailable.") from None
        recheck(request, robot_id, token)
        return FileResponse(
            path,
            media_type="video/webm",
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )
