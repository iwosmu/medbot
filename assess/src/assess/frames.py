"""Read frames from a video file or a live stream (RTSP, also anything else FFmpeg opens).

Frames come out as RGB images with their place in the stream, sampled at a
fixed step in stream time. The picture is not changed: what the detector and
the assessment see is what the camera sent.

The ffmpeg command does the reading, in its own process: assess links no FFmpeg
library (PyAV had two memory-safety advisories with no fixed release). ffmpeg
decodes every frame, keeps one every `every_s` seconds (its select filter) and
writes the kept ones to a pipe as PPM pictures. Its log (showinfo) gives each
frame's time, and the stream's codec and size.
"""

from __future__ import annotations

import queue
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO
from urllib.parse import urlsplit, urlunsplit

from PIL import Image

LIVE_SCHEMES = ("rtsp://", "rtsps://", "rtmp://", "srt://", "http://", "https://")
# Sources over TLS. FFmpeg does not check the server's certificate unless it is told to,
# so a machine in the middle could send its own video. These are opened with -tls_verify 1:
# the certificate must be one the system trusts, for this host.
TLS_SCHEMES = ("rtsps://", "https://")


def public_source(source: str) -> str:
    """The source as it may be written down: a URL loses its user name, password, query and fragment.

    A query or a fragment can hold a token (a signed link, ?key=...), so neither is kept.
    """
    if "://" not in source:
        return source
    try:
        parts = urlsplit(source)
        host = parts.hostname or ""
        if ":" in host:  # IPv6
            host = f"[{host}]"
        if parts.port:
            host += f":{parts.port}"
    except ValueError:  # not a URL urllib can read: say only its scheme
        return source.split("://", 1)[0] + "://(address not shown)"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def open_options(source: str) -> dict[str, str]:
    """FFmpeg's options for this source: TCP for RTSP, and a checked certificate for TLS."""
    lower = source.lower()
    options: dict[str, str] = {}
    if lower.startswith(("rtsp://", "rtsps://")):
        options["rtsp_transport"] = "tcp"
    if lower.startswith(TLS_SCHEMES):
        options["tls_verify"] = "1"
    return options


def is_live(source: str) -> bool:
    return source.lower().startswith(LIVE_SCHEMES)


@dataclass
class Frame:
    index: int  # the frame's number among all decoded frames, from 0
    time_s: float  # seconds since the first decoded frame
    image: Image.Image  # RGB, the camera's own size
    decode_ms: float = 0.0  # time spent reading and decoding since the frame before


@dataclass
class ReadStats:
    decoded: int = 0
    sampled: int = 0
    codec: str = ""
    width: int = 0
    height: int = 0
    decode_s: float = 0.0
    ended: str = ""  # why reading stopped: "end of file", "max seconds", "max frames"
    errors: list[str] = field(default_factory=list)


FFMPEG_MISSING = "ffmpeg is not installed: assess reads video with the ffmpeg command (macOS: brew install ffmpeg)"


def find_ffmpeg() -> str | None:
    """The ffmpeg command: on PATH, else Homebrew's usual places (a GUI app's PATH may lack them)."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if Path(candidate).is_file():
            return candidate
    return None


def ffmpeg_command(ffmpeg: str, source: str, *, every_s: float, start_s: float) -> list[str]:
    """The argv that decodes `source` and writes one RGB picture (PPM) every `every_s` seconds to stdout.

    The first frame is kept, then each frame at least `every_s` after the last kept one.
    showinfo before select logs every decoded frame, showinfo after it logs the kept ones.
    """
    argv = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "level+info"]
    for key, value in open_options(source).items():
        argv += [f"-{key}", value]
    if start_s > 0:
        argv += ["-ss", f"{start_s:.6f}", "-copyts"]  # decode from the keyframe before, drop up to start_s; keep the file's clock
    keep = f"isnan(prev_selected_t)+gte(t-prev_selected_t\\,{max(every_s - 1e-6, 0.0):.6f})"
    argv += ["-i", source, "-map", "0:v:0", "-an", "-sn", "-dn"]
    argv += ["-vf", f"showinfo=checksum=0,select={keep},showinfo=checksum=0", "-fps_mode", "passthrough"]
    argv += ["-f", "image2pipe", "-c:v", "ppm", "-pix_fmt", "rgb24", "pipe:1"]
    return argv


_SHOWINFO = re.compile(r"^\[Parsed_showinfo_(\d+) @ [^\]]*\] \[info\] n:\s*(\d+) pts:\s*\S+\s+pts_time:(\S+)")
_INPUT_VIDEO = re.compile(r"^\[info\]\s+Stream #0:\d+\S*: Video: (\w+)")
_SIZE = re.compile(r", (\d+)x(\d+)[ ,]")
_RATE = re.compile(r", ([\d.]+) fps")
_PROBLEM = re.compile(r"\[(error|fatal)\] (.*)$")
_URL = re.compile(r"[A-Za-z][\w+.-]*://[^\s'\"]+")


class _Log(threading.Thread):
    """Reads ffmpeg's log as it comes and turns it into events for read_frames.

    Events: ("opened", codec, width, height, rate), ("decoded", n, t), ("kept", n, t), ("end",).
    n is the frame's number among decoded frames, t its time in seconds (None if it has none).
    """

    def __init__(self, pipe: IO[bytes]):
        super().__init__(daemon=True)
        self.pipe = pipe
        self.events: queue.Queue[tuple] = queue.Queue()
        self.problems: list[str] = []  # ffmpeg's error and fatal messages, as it wrote them
        self.no_video = False
        self._opened = False
        self._last_n = -1

    def run(self) -> None:
        try:
            for raw in iter(self.pipe.readline, b""):
                self._line(raw.decode("utf-8", "replace").rstrip())
        except (OSError, ValueError):  # the pipe was closed under us: the reader has stopped
            pass
        finally:
            self.events.put(("end",))

    def _line(self, line: str) -> None:
        shown = _SHOWINFO.match(line)
        if shown:
            which, n, pts_time = int(shown.group(1)), int(shown.group(2)), shown.group(3)
            t = None if pts_time in ("NOPTS", "nan") else float(pts_time)
            if which == 0:
                self._last_n = n
                self.events.put(("decoded", n, t))
            else:
                self.events.put(("kept", self._last_n, t))
            return
        video = _INPUT_VIDEO.match(line)
        if video and not self._opened:
            self._opened = True
            size = _SIZE.search(line)
            rate = _RATE.search(line)
            width, height = (int(size.group(1)), int(size.group(2))) if size else (0, 0)
            self.events.put(("opened", video.group(1), width, height, float(rate.group(1)) if rate else 0.0))
            return
        problem = _PROBLEM.search(line)
        if problem:
            self.problems.append(problem.group(2))
            if "matches no streams" in line:
                self.no_video = True


def _said_safely(text: str, source: str) -> str:
    """ffmpeg's text with every address in it written as public_source writes it."""
    if "://" in source:
        text = text.replace(source, public_source(source))
    return _URL.sub(lambda m: public_source(m.group(0).rstrip(".,;:")), text)


def _why(problems: list[str], source: str) -> str:
    """The reason ffmpeg gave, short: its last fatal message, else its last error."""
    if not problems:
        return "ffmpeg stopped"
    last = problems[-1]
    for prefix in ("Error opening input files: ", "Error opening input: "):
        last = last.removeprefix(prefix)
    return _said_safely(last.rstrip("."), source)


def _read_ppm(pipe: IO[bytes]) -> Image.Image | None:
    """One picture as ffmpeg's PPM encoder writes it ("P6\n<w> <h>\n255\n" and RGB bytes); None at the end."""
    magic = pipe.readline()
    if not magic:
        return None
    size, maxval = pipe.readline(), pipe.readline()
    if magic.strip() != b"P6" or maxval.strip() != b"255":
        raise OSError("ffmpeg wrote something that is not an RGB picture")
    width, height = (int(v) for v in size.split())
    data = pipe.read(width * height * 3)
    if len(data) != width * height * 3:
        return None
    return Image.frombytes("RGB", (width, height), data)


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def read_frames(
    source: str,
    *,
    every_s: float = 0.5,
    start_s: float = 0.0,
    max_seconds: float | None = None,
    max_frames: int | None = None,
    open_timeout_s: float = 10.0,
    read_timeout_s: float = 10.0,
    stats: ReadStats | None = None,
) -> Iterator[Frame]:
    """Yield one frame every `every_s` seconds of stream time.

    `max_seconds` is stream time counted from `start_s`, `max_frames` counts
    yielded frames. A live stream has no end, so give it one of the two.
    `start_s` skips into a file; a live stream ignores it. Every frame is
    decoded (a stream cannot skip), only the sampled ones are converted and
    yielded. On a live stream, `decode_ms` includes the wait for the frame.
    ffmpeg is stopped (killed) when it opens nothing in `open_timeout_s`, when
    no frame comes for `read_timeout_s`, and when reading ends early.
    """
    stats = stats if stats is not None else ReadStats()
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise FileNotFoundError(FFMPEG_MISSING)
    live = is_live(source)
    if live or start_s <= 0:
        start_s = 0.0
    argv = ffmpeg_command(ffmpeg, source, every_s=every_s, start_s=start_s)
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise FileNotFoundError(FFMPEG_MISSING) from None
    log = _Log(proc.stderr)
    log.start()
    # FFmpeg's errors name the URL as given, password and all: they are said again without it.
    tls_hint = " (a TLS source needs a certificate this machine trusts, for this host)" if source.lower().startswith(TLS_SCHEMES) else ""
    try:
        opened = False
        deadline = time.monotonic() + open_timeout_s
        rate = 25.0
        first_t: float | None = 0.0 if start_s > 0 else None  # with a start, keep the file's own clock: time_s is the place in the file
        mark = time.perf_counter()
        stats.ended = "end of file"
        while True:
            wait = deadline - time.monotonic() if not opened else read_timeout_s
            try:
                event = log.events.get(timeout=max(wait, 0.0))
            except queue.Empty:
                _stop(proc)
                if not opened:
                    raise OSError(f"cannot open {public_source(source)}: nothing in {open_timeout_s:g} s{tls_hint}") from None
                raise OSError(f"cannot read {public_source(source)}: no frame in {read_timeout_s:g} s") from None
            kind = event[0]
            if kind == "end":
                code = proc.wait()
                if log.no_video:
                    raise ValueError(f"no video in {public_source(source)}")
                if code != 0:
                    if not opened:
                        raise OSError(f"cannot open {public_source(source)}: {_why(log.problems, source)}{tls_hint}")
                    raise OSError(f"cannot read {public_source(source)}: {_why(log.problems, source)}")
                break
            if kind == "opened":
                opened = True
                stats.codec, stats.width, stats.height = event[1], event[2], event[3]
                rate = event[4] or 25.0
                continue
            n, t = event[1], event[2]
            index = n if start_s <= 0 or t is None else round(t * rate)  # with a start: the frame's number in the file
            if t is None:  # no timestamp: fall back to the nominal rate
                t = index / rate
            else:
                if first_t is None:
                    first_t = t
                t -= first_t
            if kind == "decoded":
                opened = True  # a frame came: the source is open even if its stream line was not read
                stats.decoded += 1
                if max_seconds is not None and t - start_s > max_seconds:
                    stats.ended = "max seconds"
                    break
                continue
            # kind == "kept": ffmpeg writes this frame's picture to stdout now
            timer = threading.Timer(read_timeout_s, proc.kill)
            timer.start()
            try:
                image = _read_ppm(proc.stdout)
            finally:
                timer.cancel()
            if image is None:  # ffmpeg stopped mid-picture: its log says why
                code = proc.wait()
                raise OSError(f"cannot read {public_source(source)}: {_why(log.problems, source) if code else 'the picture was cut short'}")
            if not stats.width:
                stats.width, stats.height = image.size
            now = time.perf_counter()
            decode_ms = (now - mark) * 1000
            stats.decode_s += now - mark
            stats.sampled += 1
            yield Frame(index=index, time_s=round(t, 3), image=image, decode_ms=round(decode_ms, 2))
            mark = time.perf_counter()  # the caller's work is not decode time
            if max_frames is not None and stats.sampled >= max_frames:
                stats.ended = "max frames"
                break
    finally:
        _stop(proc)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        log.join(timeout=2)
