"""assess reads video with the ffmpeg command, in its own process, and links no FFmpeg library.

PyAV (av) carried two memory-safety advisories (AIKIDO-2026-381574, AIKIDO-2026-409945)
with no fixed release, so assess dropped it. These tests keep it out, and check what
the ffmpeg reader must do: a clear error with no ffmpeg, and ffmpeg stopped on a timeout.
"""

from __future__ import annotations

import re
import socket
import subprocess
import threading
import time
import tomllib
from pathlib import Path

import pytest
from conftest import make_video

from assess import frames
from assess.frames import ffmpeg_command, read_frames

ROOT = Path(__file__).resolve().parents[1]


def test_no_av_anywhere():
    uses = re.compile(r"^\s*(import av\b|from av\b)")
    found = [f"{p.name}:{n}" for d in ("src", "tests") for p in (ROOT / d).rglob("*.py")
             for n, line in enumerate(p.read_text().splitlines(), 1) if uses.search(line)]  # fmt: skip
    assert found == []
    dependencies = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    assert not [d for d in dependencies if re.match(r"av\b", d)]
    assert 'name = "av"' not in (ROOT / "uv.lock").read_text()


def test_the_command_is_an_argument_list_with_only_the_filters_it_needs():
    argv = ffmpeg_command("ffmpeg", "rtsps://u:p@cam.example/live", every_s=0.5, start_s=0.0)
    assert argv[argv.index("-tls_verify") + 1] == "1" and argv[argv.index("-rtsp_transport") + 1] == "tcp"
    assert argv.index("-tls_verify") < argv.index("-i")  # an input option: it must come before -i
    filters = [f.split("=", 1)[0] for f in argv[argv.index("-vf") + 1].split(",") if "=" in f and not f.startswith("gte")]
    assert set(filters) == {"showinfo", "select"}
    assert "-ss" not in argv
    started = ffmpeg_command("ffmpeg", "clip.mp4", every_s=1.0, start_s=2.0)
    assert started[started.index("-ss") + 1] == "2.000000" and "-copyts" in started


def test_no_ffmpeg_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(frames, "find_ffmpeg", lambda: None)
    with pytest.raises(FileNotFoundError, match="ffmpeg is not installed"):
        next(read_frames("clip.mp4"))


@pytest.fixture
def started(monkeypatch):
    """Every ffmpeg process read_frames starts, to check it was stopped."""
    procs: list[subprocess.Popen] = []
    real = subprocess.Popen

    def keep(*args, **kwargs):
        proc = real(*args, **kwargs)
        procs.append(proc)
        return proc

    monkeypatch.setattr(frames.subprocess, "Popen", keep)
    return procs


def _serve(handler) -> int:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)

    def loop():
        while True:
            conn, _ = server.accept()
            threading.Thread(target=handler, args=(conn,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return server.getsockname()[1]


def test_a_source_that_never_answers_is_given_up_and_ffmpeg_is_stopped(started):
    port = _serve(lambda conn: time.sleep(30))  # accepts, says nothing
    t0 = time.monotonic()
    with pytest.raises(OSError, match="cannot open .*nothing in 1 s"):
        next(read_frames(f"http://127.0.0.1:{port}/x.ts", open_timeout_s=1, read_timeout_s=1))
    assert time.monotonic() - t0 < 5
    assert started and all(p.poll() is not None for p in started)


def test_a_stream_that_stops_sending_is_given_up_and_ffmpeg_is_stopped(started, tmp_path):
    video = make_video(tmp_path / "long.mp4", seconds=20)  # longer than ffmpeg reads to learn the stream
    ts = tmp_path / "bars.ts"
    subprocess.run([frames.find_ffmpeg(), "-loglevel", "error", "-i", str(video), "-c", "copy", str(ts)], check=True)
    data = ts.read_bytes()

    def part_then_silence(conn):
        conn.recv(4096)
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\n\r\n" + data[: len(data) * 3 // 4])
        time.sleep(30)  # the rest never comes, and the connection stays open

    port = _serve(part_then_silence)
    got = []
    t0 = time.monotonic()
    with pytest.raises(OSError, match="cannot read .*no frame in 1 s"):
        for frame in read_frames(f"http://127.0.0.1:{port}/bars.ts", every_s=0.5, open_timeout_s=5, read_timeout_s=1):
            got.append(frame.time_s)
    assert got and time.monotonic() - t0 < 10  # the first part was read, then it gave up
    assert all(p.poll() is not None for p in started)
