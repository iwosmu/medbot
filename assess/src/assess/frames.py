"""Read frames from a video file or a live stream (RTSP, also anything else FFmpeg opens).

Frames come out as RGB images with their place in the stream, sampled at a
fixed step in stream time. The picture is not changed: what the detector and
the assessment see is what the camera sent.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

import av
from PIL import Image

LIVE_SCHEMES = ("rtsp://", "rtsps://", "rtmp://", "srt://", "http://", "https://")
# Sources over TLS. FFmpeg does not check the server's certificate unless it is told to,
# so a machine in the middle could send its own video. These are opened with tls_verify=1:
# the certificate must be one the system trusts (on macOS, the keychain), for this host.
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
    """
    stats = stats if stats is not None else ReadStats()
    options = open_options(source)
    # FFmpeg's errors name the URL as given, password and all: they are said again without it.
    try:
        container = av.open(source, options=options, timeout=(open_timeout_s, read_timeout_s))
    except av.error.FFmpegError as e:
        why = e.strerror or type(e).__name__
        if source.lower().startswith(TLS_SCHEMES):
            why += " (a TLS source needs a certificate this machine trusts, for this host)"
        raise OSError(f"cannot open {public_source(source)}: {why}") from None
    try:
        stream = next((s for s in container.streams if s.type == "video"), None)
        if stream is None:
            raise ValueError(f"no video in {public_source(source)}")
        stream.thread_type = "AUTO"
        stats.codec = stream.codec_context.name
        stats.width, stats.height = stream.codec_context.width, stream.codec_context.height
        first_pts: float | None = None
        live = is_live(source)
        if start_s > 0 and not live:
            container.seek(int(start_s * av.time_base))  # lands on the keyframe before; the loop skips the rest
            first_pts = 0.0  # keep the file's own clock: time_s is the place in the file
        else:
            start_s = 0.0
        next_due = start_s
        mark = time.perf_counter()
        stats.ended = "end of file"
        for frame in container.decode(stream):
            index = stats.decoded
            stats.decoded += 1
            if start_s > 0 and frame.time is not None:
                index = round(frame.time * float(stream.average_rate or 25))  # the frame's number in the file
            if frame.time is None:  # no timestamp: fall back to the nominal rate
                rate = float(stream.average_rate or 25)
                t = index / rate
            else:
                if first_pts is None:
                    first_pts = frame.time
                t = frame.time - first_pts
            if t + 1e-6 < start_s:
                continue
            if max_seconds is not None and t - start_s > max_seconds:
                stats.ended = "max seconds"
                break
            if t + 1e-6 < next_due:
                continue
            next_due = t + every_s
            image = frame.to_image()  # RGB
            now = time.perf_counter()
            decode_ms = (now - mark) * 1000
            stats.decode_s += now - mark
            stats.sampled += 1
            yield Frame(index=index, time_s=round(t, 3), image=image, decode_ms=round(decode_ms, 2))
            mark = time.perf_counter()  # the caller's work is not decode time
            if max_frames is not None and stats.sampled >= max_frames:
                stats.ended = "max frames"
                break
    except av.error.FFmpegError as e:
        raise OSError(f"cannot read {public_source(source)}: {e.strerror or type(e).__name__}") from None
    finally:
        container.close()
