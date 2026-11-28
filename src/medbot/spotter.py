"""The spotter: finds people in the camera picture (issue #5).

It is its own process, so the same file can run on the laptop today and on
the robot's Jetson later. It reads a video source (medbot's MediaMTX, a
file, or a webcam), runs a person detector on the newest frame, and prints
one JSON line for each frame it looked at:

    {"t": 1764330000.12, "people": [{"box": [x1, y1, x2, y2], "conf": 0.83}], "fps": 14.2}

A box is in parts of the picture, 0 to 1, from the top-left corner. Lines
that start with "#" are notes for a person: the model in use, a lost camera.

    uv run --group spotter python -m medbot.spotter --source clip.mp4

With `--save DIR` it also keeps the best pictures of each person it sees: a
"sighting" is one stretch of time with a person in view. Each gets a folder
DIR/ID/ with up to 3 pictures and sighting.json, and a line is printed when
it changes:

    {"sighting": {"id": "20261128-143150", "start": ..., "end": ..., "open": true, "people": 1,
                  "frames": [{"file": "0.jpg", "t": ..., "conf": 0.91, "sharp": 310.5, "boxes": [[x1, y1, x2, y2]]}]}}

medbot starts it with `--spot` and shows the boxes on the page. The detector
needs the `spotter` dependency group; medbot itself does not.

It helps a person look. A missed person is possible, and so is a box around
something that is not a person.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import threading
import time
from collections import deque
from pathlib import Path

log = logging.getLogger("medbot.spotter")
ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = ROOT / ".tools"  # not in git; the weights are downloaded once, with internet
DEFAULT_MODEL = "yolo26m.pt"
PERSON = 0  # the class number of "person" in the COCO classes these models know
SIGHTING_ID = re.compile(r"^\d{8}-\d{6}(-\d{1,3})?$")  # checked before it goes into a path
PICTURE = re.compile(r"^\d\.jpg$")
META = "sighting.json"
NOTE = "note.txt"  # the operator's words; medbot writes it, the spotter never does
NOTE_MAX = 2000


class Seen:
    """Is a person in view? Steadier than one frame.

    One frame with a box can be a false alarm, and one frame without can be
    a blurred step. A person is "seen" when `need` of the last `window`
    frames had one, and stays seen until `window` frames in a row had none.
    """

    def __init__(self, need: int = 3, window: int = 5):
        self.need = need
        self.last: deque[bool] = deque(maxlen=window)
        self.seen = False

    def add(self, people: int) -> bool:
        self.last.append(people > 0)
        hits = sum(self.last)
        if hits >= self.need:
            self.seen = True
        elif hits == 0 and len(self.last) == self.last.maxlen:
            self.seen = False
        return self.seen


class Best:
    """Which pictures of a sighting to keep: the few best, spread over time.

    A walking robot gives blurred frames, and frames a moment apart show the
    same thing. So: at most `keep` pictures, no two within `gap_s`, and a
    better one takes the place of a worse one. The score is the sharpness of
    the person's part of the picture times the detector's confidence.
    """

    def __init__(self, keep: int = 3, gap_s: float = 1.0):
        self.keep = keep
        self.gap_s = gap_s
        self.kept: list[dict] = []  # {"file", "t", "score"}, in file order

    def offer(self, t: float, score: float) -> str | None:
        """The file to write this frame to, or None when it is not worth keeping."""
        near = [k for k in self.kept if abs(t - k["t"]) < self.gap_s]
        if near:
            if len(near) > 1 or score <= near[0]["score"]:
                return None  # between two kept moments, or no better than its neighbour
            slot = near[0]
        elif len(self.kept) < self.keep:
            slot = {"file": f"{len(self.kept)}.jpg"}
            self.kept.append(slot)
        else:
            slot = min(self.kept, key=lambda k: k["score"])
            if score <= slot["score"]:
                return None
        slot["t"], slot["score"] = t, score
        return slot["file"]


def sighting_id(t: float, taken=()) -> str:
    """A sighting's name from the time it began: 20261128-143150, with -1, -2 for a second one in the same second."""
    base = time.strftime("%Y%m%d-%H%M%S", time.localtime(t))
    name, n = base, 0
    while name in taken:
        n += 1
        name = f"{base}-{n}"
    return name


def check_sighting(m) -> dict | None:
    """A sighting as the spotter wrote it, checked: nothing from it goes into a path or the page unchecked."""
    try:
        if not SIGHTING_ID.match(m["id"]):
            return None
        frames = []
        for f in m["frames"]:
            if not PICTURE.match(f["file"]):
                return None
            boxes = [[min(1.0, max(0.0, float(v))) for v in b] for b in f["boxes"]]
            if any(len(b) != 4 for b in boxes):
                return None
            frames.append({"file": f["file"], "t": float(f["t"]), "conf": float(f["conf"]), "sharp": float(f["sharp"]), "boxes": boxes})
        return {"id": m["id"], "start": float(m["start"]), "end": float(m["end"]), "open": bool(m["open"]), "people": int(m["people"]), "frames": frames}
    except (ValueError, KeyError, TypeError):
        return None


def parse(line: str) -> dict | None:
    """One line from the spotter as a checked message, or None for a note or a damaged line."""
    if not line.startswith("{"):
        return None
    try:
        m = json.loads(line)
        people = []
        for p in m["people"]:
            box = [min(1.0, max(0.0, float(v))) for v in p["box"]]
            if len(box) != 4:
                return None
            people.append({"box": box, "conf": float(p["conf"])})
        return {"t": float(m["t"]), "people": people, "fps": float(m.get("fps", 0.0))}
    except (ValueError, KeyError, TypeError):
        return None


class Newest:
    """Reads the source in a thread and keeps only the newest frame.

    The detector is slower than the camera. Without this, frames queue up
    and the boxes fall seconds behind the picture.
    """

    def __init__(self, source: str):
        self.source = source
        self.is_file = Path(source).exists()
        self._frame = None
        self._n = 0
        self._lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def _open(self):
        import cv2

        if self.source.isdigit():
            return cv2.VideoCapture(int(self.source))  # a webcam
        return cv2.VideoCapture(self.source, cv2.CAP_FFMPEG)

    def _run(self) -> None:
        told = False
        while True:
            cap = self._open()
            if not cap.isOpened():
                if not told:
                    note(f"cannot open {self.source}; trying again")
                    told = True
                time.sleep(1.0)
                continue
            if told:
                note(f"opened {self.source}")
            told = False
            fps = cap.get(5) or 30.0  # CAP_PROP_FPS
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                with self._lock:
                    self._frame, self._n = frame, self._n + 1
                if self.is_file:
                    time.sleep(1.0 / fps)  # play a file at its own speed, like a camera
            cap.release()
            if not self.is_file:
                note(f"lost {self.source}; trying again")
                told = True
                time.sleep(1.0)

    def get(self, after: int):
        """The newest frame and its number, or (None, after) when there is none newer than `after`."""
        with self._lock:
            if self._n == after:
                return None, after
            return self._frame, self._n


class Watcher:
    """medbot's side: starts the spotter process, reads its lines, and hands them to the page.

    `command` is the process to start; it must print the lines described at
    the top of this file. When it ends it is not started again: the reason
    (no model, no dependency group) does not go away by itself.
    """

    STALE_S = 3.0  # no frame looked at for this long and the page says so

    def __init__(self, command: list[str], save_dir: Path | None = None):
        self.command = command
        self.save_dir = save_dir
        self.sightings: dict[str, dict] = {}
        self.notes: dict[str, str] = {}
        if save_dir and save_dir.is_dir():  # what earlier runs saw
            for meta in sorted(save_dir.glob(f"*/{META}")):
                try:
                    m = check_sighting(json.loads(meta.read_text()))
                except (OSError, ValueError):
                    m = None
                if m and m["id"] == meta.parent.name:
                    self.sightings[m["id"]] = m | {"open": False}  # the process that had it open is gone
                    try:
                        self.notes[m["id"]] = (meta.parent / NOTE).read_text()[:NOTE_MAX]
                    except (OSError, UnicodeDecodeError):
                        pass
        self.latest: dict | None = None
        self.said: str | None = None  # the process's last note or last words
        self.ended: int | None = None
        self._seen = Seen()
        self._at = 0.0
        self._listeners: set[asyncio.Queue] = set()
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, limit=1 << 20
            )
        except OSError as e:
            self.said, self.ended = f"cannot start the spotter: {e}", -1
            return
        while True:
            try:
                raw = await self._proc.stdout.readline()
            except ValueError:  # a line with no end, such as a download's progress bar
                continue
            if not raw:
                break
            line = raw.decode(errors="replace").strip()
            m = parse(line)
            if m is None and line.startswith('{"sighting"'):
                try:
                    sighting = check_sighting(json.loads(line)["sighting"])
                except (ValueError, KeyError, TypeError):
                    sighting = None
                if sighting:
                    self.sightings[sighting["id"]] = sighting
                    continue
            if m is None:
                if line:
                    self.said = line.lstrip("# ")[:300]
                    log.info("spotter: %s", self.said)
                continue
            m["seen"] = self._seen.add(len(m["people"]))
            self.latest, self._at = m, time.monotonic()
            for q in self._listeners:
                if q.full():
                    q.get_nowait()  # a slow page gets the newest boxes, not old ones
                q.put_nowait(m)
        self.ended = await self._proc.wait()
        for m in self.sightings.values():
            m["open"] = False
        log.warning("the spotter ended (%s): %s", self.ended, self.said)

    async def close(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), 3)
            except asyncio.TimeoutError:
                self._proc.kill()
        if self._task is not None:
            self._task.cancel()

    def list_sightings(self) -> list[dict]:
        """The newest first, each with the operator's note."""
        return [m | {"note": self.notes.get(i, "")} for i, m in sorted(self.sightings.items(), reverse=True)]

    def picture(self, sighting: str, file: str) -> Path | None:
        if self.save_dir is None or sighting not in self.sightings or not PICTURE.match(file):
            return None
        path = self.save_dir / sighting / file
        return path if path.is_file() else None

    def set_note(self, sighting: str, text: str) -> bool:
        """Keep the operator's words with the sighting. False when there is no such sighting."""
        if self.save_dir is None or sighting not in self.sightings:
            return False
        text = text[:NOTE_MAX]
        (self.save_dir / sighting / NOTE).write_text(text)
        self.notes[sighting] = text
        return True

    def listen(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1)
        self._listeners.add(q)
        return q

    def leave(self, q: asyncio.Queue) -> None:
        self._listeners.discard(q)

    def status(self) -> dict:
        if self.ended is not None:
            return {"on": True, "ok": False, "detail": f"the spotter ended: {self.said or self.ended}"}
        fresh = self.latest is not None and time.monotonic() - self._at < self.STALE_S
        if not fresh:
            return {"on": True, "ok": False, "detail": self.said or "starting"}
        m = self.latest
        return {"on": True, "ok": True, "seen": m["seen"], "people": len(m["people"]), "fps": m["fps"], "detail": self.said}


class Album:
    """The spotter's side of the sightings: opens one when a person is seen, keeps its best pictures, closes it."""

    TELL_S = 1.0  # an open sighting is told to medbot at most this often

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.meta: dict | None = None
        self.best: Best | None = None
        self._told = 0.0
        self._dirty = False

    def frame(self, t: float, frame, people: list[dict], seen: bool) -> None:
        if self.meta is None:
            if not (seen and people):
                return
            taken = {d.name for d in self.root.iterdir()}
            self.meta = {"id": sighting_id(t, taken), "start": t, "end": t, "open": True, "people": 0, "frames": []}
            self.best = Best()
            (self.root / self.meta["id"]).mkdir()
        if not seen:
            self.meta["open"] = False
            self._write()
            self.meta = self.best = None
            return
        if not people:
            return  # a blurred step inside a sighting
        self.meta["end"] = t
        self.meta["people"] = max(self.meta["people"], len(people))
        top = max(people, key=lambda p: p["conf"])
        sharp = sharpness(frame, top["box"])
        file = self.best.offer(t, sharp * top["conf"])
        if file:
            import cv2

            folder = self.root / self.meta["id"]
            cv2.imwrite(str(folder / ("new-" + file)), frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
            os.replace(folder / ("new-" + file), folder / file)  # never a half-written picture under its name
            kept = [f for f in self.meta["frames"] if f["file"] != file]
            kept.append({"file": file, "t": round(t, 3), "conf": top["conf"], "sharp": round(sharp, 1), "boxes": [p["box"] for p in people]})
            self.meta["frames"] = sorted(kept, key=lambda f: f["file"])
        self._dirty = True
        if time.monotonic() - self._told >= self.TELL_S:
            self._write()

    def _write(self) -> None:
        folder = self.root / self.meta["id"]
        (folder / "new.json").write_text(json.dumps(self.meta))
        os.replace(folder / "new.json", folder / META)
        print(json.dumps({"sighting": self.meta}), flush=True)
        self._told, self._dirty = time.monotonic(), False


def sharpness(frame, box: list[float]) -> float:
    """How sharp the person's part of the picture is: the variance of its Laplacian. Blur makes it small."""
    import cv2

    h, w = frame.shape[:2]
    x1, y1, x2, y2 = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
    part = frame[y1 : max(y2, y1 + 1), x1 : max(x2, x1 + 1)]
    return float(cv2.Laplacian(cv2.cvtColor(part, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


def note(text: str) -> None:
    print(f"# {text}", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description="Find people in a video source; print one JSON line for each frame looked at.")
    p.add_argument("--source", required=True, help="an RTSP address, a video file, or a webcam number")
    p.add_argument("--model", default=DEFAULT_MODEL, help=f"the detector's weights: a name ultralytics knows, or a file (default {DEFAULT_MODEL})")
    p.add_argument("--conf", type=float, default=0.35, help="boxes below this confidence are dropped")
    p.add_argument("--size", type=int, default=640, help="the picture's longer side as the detector sees it")
    p.add_argument("--device", help="cpu, mps, cuda, 0, ... (default: the best one here)")
    p.add_argument("--max-fps", type=float, default=15.0, help="do not look at more frames a second than this")
    p.add_argument("--save", type=Path, metavar="DIR", help="keep the best pictures of each person seen in DIR (pictures of people: keep it out of git)")
    a = p.parse_args()

    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")  # MediaMTX here speaks RTSP over TCP only
    try:
        import torch
        from ultralytics import YOLO
    except ImportError as e:
        sys.exit(f"the spotter needs its dependency group: run with `uv run --group spotter ...` ({e.name} is missing)")

    model_path = Path(a.model)
    if not model_path.exists() and model_path.parent == Path("."):
        MODEL_DIR.mkdir(exist_ok=True)
        model_path = MODEL_DIR / a.model  # ultralytics downloads a known name to this place
    device = a.device or ("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")
    try:
        model = YOLO(str(model_path))
    except Exception as e:  # no internet for the first download, or not a model file
        sys.exit(f"cannot load the model {model_path}: {' '.join(str(e).split())[:300]}")
    note(f"model {model_path.name} on {device}, source {a.source}")

    album = Album(a.save) if a.save else None
    seen = Seen()
    frames = Newest(a.source)
    n = 0
    rate = 0.0
    gap = 1.0 / a.max_fps
    while True:
        start = time.monotonic()
        frame, n = frames.get(n)
        if frame is None:
            time.sleep(0.01)
            continue
        result = model.predict(frame, classes=[PERSON], conf=a.conf, imgsz=a.size, device=device, verbose=False)[0]
        people = [
            {"box": [round(float(v), 4) for v in box], "conf": round(float(conf), 3)}
            for box, conf in zip(result.boxes.xyxyn.tolist(), result.boxes.conf.tolist())
        ]
        if album:
            album.frame(time.time(), frame, people, seen.add(len(people)))
        took = time.monotonic() - start
        if took < gap:
            time.sleep(gap - took)
        took = time.monotonic() - start
        rate = 1.0 / took if rate == 0.0 else 0.9 * rate + 0.1 / took
        try:
            print(json.dumps({"t": round(time.time(), 3), "people": people, "fps": round(rate, 1)}), flush=True)
        except BrokenPipeError:  # medbot has gone
            return


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
