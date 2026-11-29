"""Pictures from the robot's RTSP stream or from a video file, each with its time."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator

import cv2
import numpy as np

from ..video import public_url  # an error message never carries the stream's user name or password


def is_live(url: str) -> bool:
    return "://" in url and not url.startswith("file://")


def frames(url: str, *, latency: float = 0.2, every: int = 1, reconnect: bool = True, stop: threading.Event | None = None,
           open_timeout: float = 15.0, clock=time.time) -> Iterator[tuple[float, np.ndarray]]:
    """(stamp, BGR picture) pairs.

    A video file: every picture in order; the stamp is the time inside the video.
    A stream: only the newest picture, so a slow reader never falls behind; the stamp
    is the laptop's clock minus latency, the guessed delay between the lens and here.
    clock: time.time by default; give time.monotonic when the odometry stamps use that. every=3 keeps each third picture. A stream that gives no picture
    within open_timeout seconds of the start raises OSError; after the first picture,
    a lost stream is opened again (reconnect) and the wait has no limit.
    """
    if not is_live(url):
        cap = cv2.VideoCapture(url)
        if not cap.isOpened():
            raise OSError(f"cannot open the video {public_url(url)}")
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        i = 0
        while True:
            ok, img = cap.read()
            if not ok:
                break
            if i % every == 0:
                yield i / fps, img
            i += 1
        cap.release()
        return
    yield from _live(url, latency, every, reconnect, stop or threading.Event(), open_timeout, clock)


def _live(url: str, latency: float, every: int, reconnect: bool, stop: threading.Event, open_timeout: float, clock) -> Iterator[tuple[float, np.ndarray]]:
    # RTSP over TCP: over UDP, lost packets smear the picture and the tags with it.
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    box: dict = {"n": 0, "img": None, "at": 0.0, "dead": False}
    cond = threading.Condition()

    def pump():
        while not stop.is_set():
            cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
            while cap.isOpened() and not stop.is_set():
                ok, img = cap.read()
                if not ok:
                    break
                with cond:
                    box.update(n=box["n"] + 1, img=img, at=clock())
                    cond.notify_all()
            cap.release()
            if not reconnect:
                break
            stop.wait(1.0)
        with cond:
            box["dead"] = True
            cond.notify_all()

    threading.Thread(target=pump, daemon=True, name="localize-frames").start()
    seen, started = 0, time.time()
    try:
        while True:
            with cond:
                cond.wait_for(lambda: box["dead"] or box["n"] >= seen + every, timeout=1.0)
                if box["n"] >= seen + every:
                    seen, img, at = box["n"], box["img"], box["at"]
                elif box["n"] == 0 and (box["dead"] or time.time() - started > open_timeout):
                    raise OSError(f"no picture from {public_url(url)} (is the stream up, and is this laptop on its network?)")
                elif box["dead"] or stop.is_set():
                    return
                else:
                    continue
            yield at - latency, img
    finally:
        stop.set()  # the reader thread ends with the loop that used it
