"""Tests for CameraRecorder (src/medbot/recorder.py) and /api/record routes."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.recorder import CameraRecorder


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg") or ("/opt/homebrew/bin/ffmpeg" if Path("/opt/homebrew/bin/ffmpeg").is_file() else None)


def test_recorder_snapshot_and_routes_without_starting(tmp_path):
    link = Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False, insecure=True)
    app = create_app(link, "rtsp://127.0.0.1:1/x", 8099, spawn_video=False, data_dir=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8099") as client:
        h = {"Host": "127.0.0.1:8099", "Origin": "http://127.0.0.1:8099"}
        r = client.get("/api/record", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["recording"] is False
        assert body["folder"].endswith("recordings")
        # Stopping when idle is a safe no-op.
        r2 = client.post("/api/record/stop", headers=h)
        assert r2.status_code == 200 and r2.json()["recording"] is False


def test_start_and_stop_answer_at_once_and_say_when_no_picture_came(tmp_path):
    """start() and stop() read the state while they hold the recorder's lock: with a plain Lock both blocked for ever."""
    rec = CameraRecorder(tmp_path / "recordings", ffmpeg=shutil.which("true") or "/usr/bin/true", path_ready=lambda name: False)
    first = rec.start()
    assert first["recording"] is True and first["file"].endswith(".mp4")
    assert rec.start()["file"] == first["file"]  # a second start changes nothing
    last = rec.stop()
    assert last["recording"] is False and "no camera video" in last["error"] and last["last_file"] is None
    assert not list((tmp_path / "recordings").glob(".tmp-*"))  # nothing is left behind
    assert rec.stop()["recording"] is False  # a stop with nothing running is harmless


def test_recorder_muxes_video_and_two_audio_tracks(tmp_path):
    ff = _ffmpeg()
    if not ff:
        pytest.skip("ffmpeg not installed")
    cam = tmp_path / "cam.mkv"
    a1 = tmp_path / "mic.ogg"
    a2 = tmp_path / "robot.ogg"
    out = tmp_path / "out.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=1:size=160x90:rate=10", "-c:v", "libx264", str(cam)], check=True)
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.6", "-c:a", "libopus", str(a1)], check=True)
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=660:duration=0.5", "-c:a", "libopus", str(a2)], check=True)
    rec = CameraRecorder(tmp_path / "recordings", ffmpeg=ff)
    rec._mux(cam, [(a1, 0.0), (a2, 0.2)], out)
    assert out.is_file() and out.stat().st_size > 2000


def test_recorder_muxes_video_only_when_no_audio(tmp_path):
    ff = _ffmpeg()
    if not ff:
        pytest.skip("ffmpeg not installed")
    cam = tmp_path / "cam.mkv"
    out = tmp_path / "out-vid.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=1:size=160x90:rate=10", "-c:v", "libx264", str(cam)], check=True)
    rec = CameraRecorder(tmp_path / "recordings", ffmpeg=ff)
    rec._mux(cam, [], out)
    assert out.is_file() and out.stat().st_size > 1000


def test_no_ffmpeg_is_a_clear_error_also_under_python_O(tmp_path, monkeypatch):
    monkeypatch.setattr("medbot.recorder._find_ffmpeg", lambda: None)
    rec = CameraRecorder(tmp_path / "recordings")
    with pytest.raises(RuntimeError, match="ffmpeg is not installed"):
        rec._spawn_video(tmp_path / "cam.mkv")
    with pytest.raises(RuntimeError, match="ffmpeg is not installed"):
        rec._mux(tmp_path / "cam.mkv", [], tmp_path / "out.mp4")
