"""Read frames from a video file or a live stream (RTSP, also anything else FFmpeg opens).

Frames come out as RGB images with their place in the stream, sampled at a
fixed step in stream time. The picture is not changed: what the detector and
the assessment see is what the camera sent.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field

import av
from PIL import Image

LIVE_SCHEMES = ("rtsp://", "rtsps://", "rtmp://", "srt://", "http://", "https://")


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
    max_seconds: float | None = None,
    max_frames: int | None = None,
    open_timeout_s: float = 10.0,
    read_timeout_s: float = 10.0,
    stats: ReadStats | None = None,
) -> Iterator[Frame]:
    """Yield one frame every `every_s` seconds of stream time.

    `max_seconds` is stream time, `max_frames` counts yielded frames. A live
    stream has no end, so give it one of the two. Every frame is decoded (a
    stream cannot skip), only the sampled ones are converted and yielded.
    """
    stats = stats if stats is not None else ReadStats()
    options = {"rtsp_transport": "tcp"} if source.lower().startswith(("rtsp://", "rtsps://")) else {}
    container = av.open(source, options=options, timeout=(open_timeout_s, read_timeout_s))
    try:
        stream = next((s for s in container.streams if s.type == "video"), None)
        if stream is None:
            raise ValueError(f"no video in {source}")
        stream.thread_type = "AUTO"
        stats.codec = stream.codec_context.name
        stats.width, stats.height = stream.codec_context.width, stream.codec_context.height
        first_pts: float | None = None
        next_due = 0.0
        mark = time.perf_counter()
        stats.ended = "end of file"
        for frame in container.decode(stream):
            index = stats.decoded
            stats.decoded += 1
            if frame.time is None:  # no timestamp: fall back to the nominal rate
                rate = float(stream.average_rate or 25)
                t = index / rate
            else:
                if first_pts is None:
                    first_pts = frame.time
                t = frame.time - first_pts
            if max_seconds is not None and t > max_seconds:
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
    finally:
        container.close()
