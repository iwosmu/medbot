"""Record Cerber's raw camera stream + live voice audio directly to a folder as an MP4.

Reads from medbot's local MediaMTX over loopback RTSP:
- cam          raw H.264 video (-c:v copy, no re-encoding during capture)
- phone-mic    the person's microphone on the phone (started automatically when active)
- phone-robot  Cerber's own voice (started automatically when Cerber talks)

On stop, muxes the raw video + captured audio tracks (aligned by start offset) into a
single MP4 file in `<data_dir>/recordings/` (with `-c:v copy -movflags +faststart`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request

from .video import api_auth_header, reader_rtsp_base

log = logging.getLogger("medbot.recorder")

RTSP_BASE = reader_rtsp_base()  # the read-only user "reader" (mediamtx.yml): ffmpeg takes a password only in the URL
MTX_API = "http://127.0.0.1:9997"


def _find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if Path(candidate).is_file():
            return candidate
    return None


def _path_ready(name: str, api_base: str = MTX_API) -> bool:
    try:
        ask = urllib.request.Request(f"{api_base}/v3/paths/get/{name}", headers=api_auth_header())  # the API needs medbot's password
        with urllib.request.urlopen(ask, timeout=0.6) as r:
            if r.status != 200:
                return False
            return bool(json.loads(r.read()).get("ready"))
    except (OSError, ValueError, urllib.error.URLError):
        return False


def _stop_ffmpeg(proc: subprocess.Popen, wait_s: float = 4.0) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=wait_s)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.terminate()
        proc.wait(timeout=2.0)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.kill()
        proc.wait(timeout=1.0)
    except OSError:
        pass


class CameraRecorder:
    """One active raw camera + voice audio recording session at a time."""

    def __init__(
        self,
        folder: Path,
        *,
        rtsp_base: str = RTSP_BASE,
        api_base: str = MTX_API,
        ffmpeg: str | None = None,
        clock: Callable[[], float] = time.monotonic,
        path_ready: Callable[[str], bool] | None = None,
    ) -> None:
        self.folder = Path(folder)
        self.rtsp_base = rtsp_base.rstrip("/")
        self.api_base = api_base.rstrip("/")
        self.ffmpeg = ffmpeg or _find_ffmpeg()
        self.clock = clock
        self._path_ready = path_ready or (lambda name: _path_ready(name, self.api_base))
        self._lock = threading.RLock()  # start() and stop() read snapshot() while they hold it
        self._recording = False
        self._started_at: float | None = None
        self._stem: str | None = None
        self._tmp_dir: Path | None = None
        self._cam_proc: subprocess.Popen | None = None
        self._audio_procs: dict[str, tuple[subprocess.Popen, Path, float]] = {}  # key -> (proc, file, offset_s)
        self._audio_seq = 0
        self._stop_ev = threading.Event()
        self._watch_thread: threading.Thread | None = None
        self.last_file: str | None = None
        self.last_path: str | None = None
        self.last_error: str | None = None

    def snapshot(self) -> dict:
        with self._lock:
            elapsed = None if (not self._recording or self._started_at is None) else round(max(0.0, self.clock() - self._started_at), 1)
            return {
                "recording": self._recording,
                "seconds": elapsed,
                "file": None if not self._recording or not self._stem else f"{self._stem}.mp4",
                "folder": str(self.folder),
                "last_file": self.last_file,
                "last_path": self.last_path,
                "error": self.last_error,
                "ffmpeg": self.ffmpeg is not None,
            }

    def _ffmpeg(self) -> str:
        """The ffmpeg program. A real check, not an assert: it holds under python -O too."""
        if self.ffmpeg is None:
            raise RuntimeError("ffmpeg is not installed on this machine")
        return self.ffmpeg

    def _spawn_video(self, out_file: Path) -> subprocess.Popen:
        cmd = [
            self._ffmpeg(), "-y", "-loglevel", "warning",
            "-rtsp_transport", "tcp",
            "-i", f"{self.rtsp_base}/cam",
            "-c:v", "copy", "-an",
            str(out_file),
        ]
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _spawn_audio(self, stream_name: str, out_file: Path) -> subprocess.Popen:
        cmd = [
            self._ffmpeg(), "-y", "-loglevel", "warning",
            "-rtsp_transport", "tcp",
            "-i", f"{self.rtsp_base}/{stream_name}",
            "-vn", "-c:a", "libopus", "-b:a", "48k",
            str(out_file),
        ]
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _watch_audio(self) -> None:
        """Start capturing phone-mic / phone-robot whenever those streams become ready."""
        active_by_stream: dict[str, subprocess.Popen] = {}
        while not self._stop_ev.wait(0.3):
            for name in ("phone-mic", "phone-robot"):
                proc = active_by_stream.get(name)
                if proc is not None and proc.poll() is None:
                    continue
                if not self._path_ready(name):
                    continue
                with self._lock:
                    if not self._recording or self._tmp_dir is None or self._started_at is None:
                        return
                    self._audio_seq += 1
                    seg_file = self._tmp_dir / f"{name}-{self._audio_seq}.ogg"
                    offset_s = max(0.0, self.clock() - self._started_at)
                    try:
                        p = self._spawn_audio(name, seg_file)
                    except OSError as e:
                        log.warning("cannot start audio capture for %s: %s", name, e)
                        continue
                    active_by_stream[name] = p
                    self._audio_procs[f"{name}-{self._audio_seq}"] = (p, seg_file, offset_s)

    def start(self) -> dict:
        if self.ffmpeg is None:
            raise RuntimeError("ffmpeg is not installed on this machine")
        with self._lock:
            if self._recording:
                return self.snapshot()
            self.folder.mkdir(parents=True, exist_ok=True)
            stem = "cerber-" + datetime.now().strftime("%Y%m%d-%H%M%S")
            tmp_dir = self.folder / f".tmp-{stem}"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            cam_file = tmp_dir / "cam.mkv"
            t0 = self.clock()
            cam_proc = self._spawn_video(cam_file)
            self._recording = True
            self._started_at = t0
            self._stem = stem
            self._tmp_dir = tmp_dir
            self._cam_proc = cam_proc
            self._audio_procs = {}
            self._audio_seq = 0
            self.last_error = None
            self._stop_ev.clear()
            for name in ("phone-mic", "phone-robot"):
                if self._path_ready(name):
                    self._audio_seq += 1
                    seg_file = tmp_dir / f"{name}-{self._audio_seq}.ogg"
                    try:
                        self._audio_procs[f"{name}-{self._audio_seq}"] = (self._spawn_audio(name, seg_file), seg_file, 0.0)
                    except OSError:
                        pass
            self._watch_thread = threading.Thread(target=self._watch_audio, name="camera-record-audio", daemon=True)
            self._watch_thread.start()
            return self.snapshot()

    def stop(self) -> dict:
        with self._lock:
            if not self._recording:
                return self.snapshot()
            self._recording = False
            self._stop_ev.set()
            cam_proc = self._cam_proc
            audio_items = list(self._audio_procs.values())
            tmp_dir = self._tmp_dir
            stem = self._stem
            watch_thread = self._watch_thread
            self._cam_proc = None
            self._audio_procs = {}
            self._tmp_dir = None
            self._stem = None
            self._started_at = None
            self._watch_thread = None

        if watch_thread is not None:
            watch_thread.join(timeout=1.5)
        if cam_proc is not None:
            _stop_ffmpeg(cam_proc)
        for proc, _, _ in audio_items:
            _stop_ffmpeg(proc)

        if tmp_dir is None or stem is None:  # set with _recording under the lock; a real check, also under python -O
            raise RuntimeError("recorder: a recording with no folder or name")
        cam_file = tmp_dir / "cam.mkv"
        out_mp4 = self.folder / f"{stem}.mp4"
        try:
            if not cam_file.exists() or cam_file.stat().st_size < 1024:
                self.last_error = "no camera video was received during recording"
                return self.snapshot()
            valid_audio = [(f, off) for _, f, off in audio_items if f.exists() and f.stat().st_size > 256]
            self._mux(cam_file, valid_audio, out_mp4)
            self.last_file = out_mp4.name
            self.last_path = str(out_mp4)
            self.last_error = None
        except Exception as e:
            self.last_error = f"recording finalize failed: {e}"
            log.warning("recording finalize failed: %s", e)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return self.snapshot()

    def _mux(self, cam_file: Path, audio_tracks: list[tuple[Path, float]], out_mp4: Path) -> None:
        ffmpeg = self._ffmpeg()
        if not audio_tracks:
            cmd = [
                ffmpeg, "-y", "-loglevel", "warning",
                "-i", str(cam_file),
                "-c:v", "copy", "-an", "-movflags", "+faststart",
                str(out_mp4),
            ]
            subprocess.run(cmd, check=True, timeout=60)
            return
        cmd = [ffmpeg, "-y", "-loglevel", "warning", "-i", str(cam_file)]
        filters = []
        labels = []
        for idx, (af, off_s) in enumerate(audio_tracks, start=1):
            cmd.extend(["-i", str(af)])
            delay_ms = max(0, int(round(off_s * 1000)))
            label = f"a{idx}"
            filters.append(f"[{idx}:a]adelay={delay_ms}|{delay_ms}[{label}]")
            labels.append(f"[{label}]")
        if len(labels) == 1:
            fc = filters[0].replace(f"{labels[0]}", "[aout]")
        else:
            fc = ";".join(filters) + f";{''.join(labels)}amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0[aout]"
        cmd.extend([
            "-filter_complex", fc,
            "-map", "0:v:0", "-map", "[aout]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",  # no -shortest: a short voice track must not cut the camera's video
            str(out_mp4),
        ])
        subprocess.run(cmd, check=True, timeout=120)


def mount(app: FastAPI, guard, shutdown: list, recorder: CameraRecorder) -> None:
    """Add GET /api/record, POST /api/record/start, POST /api/record/stop behind the page guard."""
    app.state.camera_recorder = recorder

    async def stop_on_shutdown() -> None:
        await asyncio.to_thread(recorder.stop)

    shutdown.append(stop_on_shutdown)

    @app.get("/api/record")
    async def record_status(request: Request) -> dict:
        guard(request)
        return recorder.snapshot()

    @app.post("/api/record/start")
    async def record_start(request: Request) -> dict:
        guard(request)
        try:
            return await asyncio.to_thread(recorder.start)
        except RuntimeError as e:
            raise HTTPException(503, str(e)) from None

    @app.post("/api/record/stop")
    async def record_stop(request: Request) -> dict:
        guard(request)
        return await asyncio.to_thread(recorder.stop)
