"""The scan from the phone, with one button: received over TCP, checked, made into a map, shown at once.

With --phone-scan [HOST:]PORT, medbot listens on that TCP port for the
phone app's "Send scan to laptop". It is reachable from the network, so it
trusts nothing it reads:

- Only a live pose sender may send: the connection's address must have
  sent a valid pose in the last LIVE_S seconds (--phone-pose), and the
  upload's session must be that sender's session and the session medbot
  follows now. Any other address gets a refusal and nothing more.
- One upload at a time, from the first byte until its map is made.
- A size cap (MAX_BYTES), counted while reading; a time limit on the
  header, on each read, and on the whole upload.
- medbot names the file (scan-<time>.ply under <data dir>/scans), never
  the phone. The PLY header is checked (check_ply) before anything else
  reads the file. Nothing in it is run: the map is made by
  scripts/scan-to-map.py, which reads it as numbers.

The wire, "medbot phone scan v1", JSON lines then the bytes:

    phone  -> {"v":1,"t":"scan","session":"<uuid>","bytes":<n>}\n
    laptop -> {"v":1,"t":"go"}\n          or {"v":1,"t":"refused","why":"..."}\n and the end
    phone  -> <n> bytes: the PLY as the app's Export writes it
    laptop -> {"v":1,"t":"received","bytes":<n>,"points":<count>}\n
    laptop -> {"v":1,"t":"done","map":{"name","version","width_m","height_m","cloud"}}\n
              or {"v":1,"t":"failed","why":"..."}\n

After the map, the job also writes the clean model beside it
(scripts/scan-to-model.py, <name>.model.json); the phone does not wait for
that. Not the mesh (scripts/scan-to-mesh.py): it needs the points' normals,
which the app's PLY does not have, and open3d.

The new map is the "current map" (CurrentMap): the drive page asks
/api/scan, sees its version go up, and draws it with no restart. The phone
is placed on it from its medbot_place. The panel takes it too, with no
restart (PanelContext.use_map): a new twin on the new map, the new cloud,
and the model when it is made; the page hears "map" and then "model" on
/ws/twin. A real walk (--allow-walk) still keeps the map medbot started
with: it refuses after a scan (docs/autonomy.md, "One map").
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import logging
import os
import shutil
import socket
import sys
import time
import uuid
from pathlib import Path
from typing import Callable

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response

from .phonepose import EVERY_INTERFACE, PhonePose, read_place_frame
from .voice import offline

log = logging.getLogger("medbot.phonescan")

DEFAULT_PORT = 47801
VERSION = 1
MAX_BYTES = 300 * 1024 * 1024  # a full scan of the app is about 2.4 M points, 29 MB: ten times that
MAX_HEADER = 1024  # the JSON line before the bytes
LIVE_S = 5.0  # the sender's newest pose may be this old
HEADER_S = 10.0  # the header line must come within this
READ_S = 20.0  # no byte for this long: the upload is dead
UPLOAD_S = 900.0  # the whole upload: 300 MB at 2.7 Mbit/s
JOB_S = 300.0  # scan-to-map.py must be done in this
CHUNK = 1 << 20
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "scan-to-map.py"
MODEL_SCRIPT = SCRIPT.with_name("scan-to-model.py")  # the clean model for the panel (docs/mapping.md, section 7)

# --- the PLY check -------------------------------------------------------------

APP_MARK = "medbot phone scan"  # the first comment of the app's export (scripts/scan-to-map.py, APP_MARK)
MAX_PLY_HEADER = 8192
MAX_COMMENTS = 32
MAX_COORD_M = 1000.0  # a point farther than this from the session's start is not from a room scan
POINT_BYTES = 12  # float x, y, z, little-endian


class PlyError(ValueError):
    """The file is not a scan as the app writes it; the message says why."""


def check_ply(path: Path, size: int) -> dict:
    """Check a scan file before anything else reads it. Returns its facts; raises PlyError.

    Only the app's own format passes: ASCII header lines "ply",
    "format binary_little_endian 1.0", comments, "element vertex N",
    "property float x|y|z", "end_header"; then exactly N x 12 bytes of finite
    floats within MAX_COORD_M. One of the comments is APP_MARK's line.
    """
    with open(path, "rb") as f:
        head = f.read(MAX_PLY_HEADER)
    end = head.find(b"end_header\n")
    if end < 0:
        raise PlyError(f"no end_header in the first {MAX_PLY_HEADER} bytes")
    try:
        text = head[:end].decode("ascii")
    except UnicodeDecodeError:
        raise PlyError("the header is not plain ASCII") from None
    if any(not (c.isprintable() or c == "\n") for c in text):
        raise PlyError("the header has control characters")
    lines = text.split("\n")
    if lines[-1] != "":
        raise PlyError("end_header is not on a line of its own")
    lines = lines[:-1]
    if lines[:2] != ["ply", "format binary_little_endian 1.0"]:
        raise PlyError('the header must start "ply", "format binary_little_endian 1.0"')
    comments = []
    i = 2
    while i < len(lines) and lines[i].startswith("comment "):
        comments.append(lines[i][len("comment ") :])
        i += 1
    if len(comments) > MAX_COMMENTS:
        raise PlyError(f"more than {MAX_COMMENTS} comments")
    rest = lines[i:]
    if len(rest) != 4 or rest[1:] != ["property float x", "property float y", "property float z"]:
        raise PlyError("the vertices must be float x, y, z and nothing else")
    words = rest[0].split(" ")
    if len(words) != 3 or words[:2] != ["element", "vertex"] or not words[2].isdigit() or len(words[2]) > 10:
        raise PlyError('"element vertex <count>" must come after the comments')
    count = int(words[2])
    body = end + len(b"end_header\n")
    if count == 0:
        raise PlyError("the scan has no points")
    if body + count * POINT_BYTES != size:
        raise PlyError(f"{count:,} points take {count * POINT_BYTES:,} bytes after the header; the file has {size - body:,}")
    if not comments or not comments[0].startswith(APP_MARK):
        raise PlyError(f'not a scan from the app: the first comment is not "{APP_MARK}, ..."')
    session = place = None
    saved = False
    for c in comments:
        head_word, _, value = c.partition(" ")
        if head_word == "session":
            session = _uuid(value)
        elif head_word == "place":
            place = _uuid(value)
        elif head_word == "saved_place":
            saved = value.startswith("yes")
    points = np.memmap(path, dtype="<f4", mode="r", offset=body, shape=(count, 3))
    try:
        for start in range(0, count, 1 << 20):  # in slices: a bounded amount of memory for any size
            part = points[start : start + (1 << 20)]
            if not np.isfinite(part).all():
                raise PlyError("a point is not a finite number")
            if np.abs(part).max() > MAX_COORD_M:
                raise PlyError(f"a point is more than {MAX_COORD_M:.0f} m away: not a room scan")
    finally:
        del points
    return {"points": count, "source": comments[0], "session": session, "saved_place": saved, "place": place}


def _uuid(text: str) -> str | None:
    try:
        return str(uuid.UUID(text.strip()))
    except ValueError:
        return None


# --- the current map -------------------------------------------------------------


class CurrentMap:
    """The newest map made from a phone scan, and its version (0: none yet; it goes up by one each time)."""

    def __init__(self) -> None:
        self.version = 0
        self.file: Path | None = None
        self.map: dict | None = None  # app.load_map()'s result
        self.cells_gz = b""
        self.cloud: dict | None = None  # panel.load_cloud()'s result

    def use(self, map_file: Path) -> dict:
        """Load map_file and make it current: all of it, or nothing (raises ValueError)."""
        from .app import load_map  # here: app imports this module
        from .panel import load_cloud

        floor_map = load_map(map_file)
        cloud = load_cloud(map_file)
        cells_gz = gzip.compress(floor_map["cells"], 6)
        # One step on the event loop: a request sees the old map or the new one, never a mix.
        self.file, self.map, self.cells_gz, self.cloud = map_file, floor_map, cells_gz, cloud
        self.version += 1
        return floor_map

    def facts(self) -> dict | None:
        if self.map is None:
            return None
        facts = {k: v for k, v in self.map.items() if k not in ("file", "cells")}
        return facts | {"version": self.version, "image": "/api/scan/map/image", "cells": "/api/scan/map/cells", "cloud": self.cloud is not None}


# --- the listener ----------------------------------------------------------------


def listen(spec: str) -> socket.socket:
    """Bind TCP on "[HOST:]PORT" and listen. The host is 0.0.0.0 when not given. Raises ValueError."""
    host, _, port = spec.rpartition(":")
    try:
        number = int(port)
        if not 0 <= number <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError(f"--phone-scan {spec}: give [HOST:]PORT, for example {DEFAULT_PORT}") from None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host or EVERY_INTERFACE, number))
        sock.listen(4)
    except OSError as e:
        sock.close()
        raise ValueError(f"--phone-scan {spec}: cannot listen on TCP {host or EVERY_INTERFACE}:{number}: {e.strerror or e}") from None
    sock.setblocking(False)
    return sock


class Refused(Exception):
    """Said to the sender as {"t":"refused","why": str(e)}."""


def width_m(m: dict) -> float:
    return round(m["width"] * m["resolution"], 2)


def height_m(m: dict) -> float:
    return round(m["height"] * m["resolution"], 2)


class PhoneScan:
    """The scan listener, the map job and the current map. start() and close() go into the app's lifespan (mount)."""

    def __init__(
        self, sock: socket.socket, phone: PhonePose, scans_dir: Path, maps_dir: Path, *,
        script: Path = SCRIPT, model_script: Path | None = MODEL_SCRIPT, clock: Callable[[], float] = time.monotonic,
        header_s: float = HEADER_S, read_s: float = READ_S, upload_s: float = UPLOAD_S, job_s: float = JOB_S, max_bytes: int = MAX_BYTES,
    ) -> None:  # fmt: skip
        self.sock, self.phone, self.scans_dir, self.maps_dir, self.script, self.clock = sock, phone, scans_dir, maps_dir, script, clock
        self.model_script = model_script if model_script is not None and model_script.is_file() else None
        self.header_s, self.read_s, self.upload_s, self.job_s, self.max_bytes = header_s, read_s, upload_s, job_s, max_bytes
        self.address = "%s:%d" % sock.getsockname()[:2]
        self.current = CurrentMap()
        self.state = "idle"  # idle | receiving | checking | making | modelling
        self.got = self.expected = 0
        self.last: dict | None = None  # the newest upload's end: {"t": "done"|"failed"|"refused", ..., "at": unix s}
        self.refused = 0
        self.busy = False
        self._server: asyncio.base_events.Server | None = None
        self._jobs: set[asyncio.Task] = set()
        # Who wants to know: each new map (map file, app.load_map()'s result), and each model made beside it (its map
        # file). mount() puts the panel here, so the panel takes the new space with no restart (PanelContext.use_map).
        self.on_map: list[Callable[[Path, dict], None]] = []
        self.on_model: list[Callable[[Path], None]] = []
        self.inbox: offline.Inbox | None = None  # interviews made without connection (voice/offline.py); mount() sets it

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._client, sock=self.sock, limit=MAX_HEADER)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        else:
            self.sock.close()
        jobs = list(self._jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)  # their scripts are killed and reaped before the loop ends

    def sender_session(self, ip: str) -> str | None:
        """The session this address sends poses in, if a valid pose came from it in the last LIVE_S; else None."""
        now = self.phone.clock()
        live = [p for (host, _), p in self.phone.peers.items() if host == ip and now - p.last_pose <= LIVE_S]
        if not live:
            return None
        newest = max(live, key=lambda p: p.last_pose)
        return _uuid(newest.session)

    def snapshot(self) -> dict:
        return {
            "listening": self.address,
            "state": self.state,
            "received": self.got if self.state == "receiving" else None,
            "of": self.expected if self.state == "receiving" else None,
            "last": self.last,
            "refused": self.refused,
            "map": self.current.facts(),
        }

    # --- one connection ---

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        ip = (writer.get_extra_info("peername") or ("?",))[0]
        job = None
        try:
            try:
                job = await self._receive(ip, reader, writer)
            except Refused as e:
                self.refused += 1
                log.info("scan from %s refused: %s", ip, e)
                await _say(writer, {"t": "refused", "why": str(e)})
                return
            if job is None:
                return
            result = await asyncio.shield(job)  # the phone may go away: the map is still made
            await _say(writer, result)
        except (ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError, OSError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _receive(self, ip: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> asyncio.Task | None:
        """Read and check one upload. Returns the map job, or raises Refused (said to the sender)."""
        sending = self.sender_session(ip)
        if sending is None:
            raise Refused("this address sends no pose: start streaming in the app first")
        try:
            line = await asyncio.wait_for(reader.readuntil(b"\n"), self.header_s)
        except (asyncio.LimitOverrunError, asyncio.IncompleteReadError, ValueError):
            raise Refused(f"the first line must be a JSON header under {MAX_HEADER} bytes") from None
        except asyncio.TimeoutError:
            raise Refused(f"no header within {self.header_s:.0f} s") from None
        msg = _json_line(line)
        if msg.get("t") == "interview":  # an interview the phone made without connection (voice/offline.py): small, beside a scan
            await self._interview(msg, sending, reader, writer)
            return None
        if self.busy:
            raise Refused("busy: another scan is being received or made; try again in a minute")
        self.busy = True
        part: Path | None = None
        try:
            size, session = self._header(msg)
            if session != sending or session != self.phone.tracker.session:
                raise Refused("the scan's session is not the session this phone sends poses in now")
            if size > self.max_bytes:
                raise Refused(f"{size:,} bytes is more than the {self.max_bytes:,} medbot takes")
            self.scans_dir.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.scans_dir).free < 3 * size:
                raise Refused("not enough free disk on the laptop")
            stamp = time.strftime("%Y%m%d-%H%M%S")
            name = f"scan-{stamp}"
            n = 1
            while (self.scans_dir / f"{name}.ply").exists() or (self.maps_dir / f"{name}.yaml").exists():
                n += 1
                name = f"scan-{stamp}-{n}"
            part = self.scans_dir / f"{name}.ply.part"
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            self.state, self.got, self.expected = "receiving", 0, size
            await _say(writer, {"t": "go"})
            started = self.clock()
            with os.fdopen(fd, "wb") as f:
                while self.got < size:
                    left = self.upload_s - (self.clock() - started)
                    if left <= 0:
                        raise Refused(f"the upload took more than {self.upload_s:.0f} s")
                    try:
                        chunk = await asyncio.wait_for(reader.read(min(CHUNK, size - self.got)), min(self.read_s, left))
                    except asyncio.TimeoutError:
                        raise Refused(f"no data for {self.read_s:.0f} s") from None
                    if not chunk:
                        raise Refused(f"the upload ended after {self.got:,} of {size:,} bytes")
                    f.write(chunk)
                    self.got += len(chunk)
            self.state = "checking"
            try:
                facts = await asyncio.to_thread(check_ply, part, size)
            except (PlyError, OSError) as e:
                raise Refused(f"not a scan medbot can use: {e}") from None
            ply = part.with_name(f"{name}.ply")
            os.replace(part, ply)
            part = None
            log.info("scan from %s: %s, %d points, %d bytes", ip, ply, facts["points"], size)
            await _say(writer, {"t": "received", "bytes": size, "points": facts["points"]})
            self.state = "making"
            return self._spawn(self._make(ply, name, facts))
        except BaseException as e:
            if part is not None:
                with contextlib.suppress(OSError):
                    part.unlink()
            self.state, self.busy = "idle", False
            if isinstance(e, Refused):
                self.last = {"t": "refused", "why": str(e), "at": round(time.time(), 3)}
            raise

    async def _interview(self, msg: dict, sending: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """One interview from the phone, behind the same checks as a scan: filed in the mission folder, or Refused."""
        inbox = self.inbox
        if inbox is None:
            raise Refused("this medbot files no interviews")
        session, phone_id, size, audio = msg.get("session"), msg.get("id"), msg.get("json"), msg.get("audio")
        if not isinstance(session, str) or _uuid(session) is None:
            raise Refused('"session" must be a uuid')
        if _uuid(session) != sending or sending != self.phone.tracker.session:
            raise Refused("the interview's session is not the session this phone sends poses in now")
        if not isinstance(phone_id, str) or not offline.PHONE_ID.fullmatch(phone_id):
            raise Refused('"id" must be letters, digits, _ or -')
        if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= offline.MAX_JSON:
            raise Refused(f'"json" must be a whole number from 1 to {offline.MAX_JSON}')
        if isinstance(audio, bool) or not isinstance(audio, int) or not 0 <= audio <= offline.MAX_AUDIO:
            raise Refused(f'"audio" must be a whole number from 0 to {offline.MAX_AUDIO}')
        known = inbox.filed(phone_id)
        if known is not None:  # sent again: filed once
            await _say(writer, {"t": "filed"} | known | {"again": True})
            return
        await _say(writer, {"t": "go"})
        started = self.clock()
        data = bytearray()
        while len(data) < size + audio:
            left = self.upload_s - (self.clock() - started)
            if left <= 0:
                raise Refused(f"the upload took more than {self.upload_s:.0f} s")
            try:
                chunk = await asyncio.wait_for(reader.read(min(CHUNK, size + audio - len(data))), min(self.read_s, left))
            except asyncio.TimeoutError:
                raise Refused(f"no data for {self.read_s:.0f} s") from None
            if not chunk:
                raise Refused(f"the upload ended after {len(data):,} of {size + audio:,} bytes")
            data += chunk
        try:
            filed = await asyncio.to_thread(inbox.file, bytes(data[:size]), bytes(data[size:]))
        except offline.Bad as e:
            raise Refused(f"not an interview medbot can file: {e}") from None
        except OSError as e:
            raise Refused(f"the laptop could not save it: {type(e).__name__}") from None
        await _say(writer, {"t": "filed"} | filed)

    def _header(self, msg: dict | bytes) -> tuple[int, str]:
        if isinstance(msg, bytes):
            msg = _json_line(msg)
        if msg.get("v") != VERSION or msg.get("t") != "scan":
            raise Refused(f'the header must be {{"v":{VERSION},"t":"scan",...}}')
        size, session = msg.get("bytes"), msg.get("session")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise Refused('"bytes" must be a whole number above 0')
        if not isinstance(session, str) or _uuid(session) is None:
            raise Refused('"session" must be a uuid')
        return size, _uuid(session)

    # --- the map job ---

    async def _make(self, ply: Path, name: str, facts: dict) -> dict:
        """scripts/scan-to-map.py --cloud into maps_dir/<name>, then make it the current map. Never raises.

        After the map: scripts/scan-to-model.py, the clean model beside it, as a second step
        (_model). The phone and the page do not wait for it; the next upload does."""
        started = self.clock()
        modelling = False
        try:
            result = await self._map(ply, name)
            if result["t"] == "done":
                result["map"]["seconds"] = round(self.clock() - started, 2)
                if self.model_script is not None:
                    modelling = True
                    self.state = "modelling"
                    self._spawn(self._model(ply, self.maps_dir / f"{name}.yaml"))
            return result
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001  the phone and the page get a reason, medbot goes on
            log.exception("making the map from %s failed", ply)
            return self._end({"t": "failed", "why": f"{type(e).__name__}: {e}"})
        finally:
            if not modelling:
                self.state, self.busy = "idle", False

    def _spawn(self, work) -> asyncio.Task:
        job = asyncio.create_task(work)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        return job

    async def _run(self, script: Path, *args: str) -> tuple[int, str, str] | None:
        """Run a script of this repository with this Python. None when it took longer than job_s (it is killed)."""
        # -I: no PYTHONPATH, no user site, not the script's folder on the path. The scan is an argument, read as numbers.
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(script), *args,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), self.job_s)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return None
        except asyncio.CancelledError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            raise
        return proc.returncode, stdout.decode("utf-8", "replace"), stderr.decode("utf-8", "replace")

    @staticmethod
    def _why(code: int, stdout: str, stderr: str, prefix: str) -> str:
        words = (stderr or stdout).strip().splitlines()
        return (words[-1] if words else f"exit {code}").removeprefix(prefix)[:300]

    async def _map(self, ply: Path, name: str) -> dict:
        if not self.script.is_file():
            return self._end({"t": "failed", "why": f"no {self.script.name} beside medbot"})
        self.maps_dir.mkdir(parents=True, exist_ok=True)
        out = self.maps_dir / name
        ran = await self._run(self.script, str(ply), "--cloud", "-o", str(out))
        if ran is None:
            return self._end({"t": "failed", "why": f"making the map took more than {self.job_s:.0f} s"})
        code, stdout, stderr = ran
        if code != 0:
            return self._end({"t": "failed", "why": self._why(code, stdout, stderr, "scan-to-map: ")})
        yml = out.with_suffix(".yaml")
        try:
            floor_map = self.current.use(yml)
        except ValueError as e:
            return self._end({"t": "failed", "why": f"the map made cannot be used: {e}"[:300]})
        # The phone is placed on the new map from its medbot_place; an operator's alignment was on the old map.
        self.phone.tracker.place = read_place_frame(yml)
        self.phone.tracker.alignment = None
        self._tell(self.on_map, yml, floor_map)
        log.info("map %s made from the phone's scan: %.1f x %.1f m, version %d", yml, width_m(floor_map), height_m(floor_map), self.current.version)
        report = stdout.strip().splitlines()
        return self._end({
            "t": "done",
            "map": {"name": floor_map["name"], "version": self.current.version, "width_m": width_m(floor_map), "height_m": height_m(floor_map),
                    "cloud": self.current.cloud is not None},
            "note": next((line[11:].strip() for line in report if line.startswith("note")), None),
        })  # fmt: skip

    async def _model(self, ply: Path, yml: Path) -> None:
        """scripts/scan-to-model.py: <name>.model.json beside the map, for the panel after a restart. Never raises."""
        started = self.clock()
        try:
            ran = await self._run(self.model_script, str(ply), "--map", str(yml))
            if ran is None:
                model = {"made": False, "why": f"took more than {self.job_s:.0f} s"}
            elif ran[0] != 0:
                model = {"made": False, "why": self._why(*ran, "scan-to-model: ")}
            else:
                # A model made with a lower wall top than asked, or with no walls, says so in its "note" line.
                said = ran[1].splitlines()
                model = {"made": True, "note": next((line[11:].strip() for line in said if line.startswith("note")), None)}
                model["height"] = next((line[11:].strip() for line in said if line.startswith("height")), None)
                if yml == self.current.file:  # not when a newer map came meanwhile
                    self._tell(self.on_model, yml)
            model["seconds"] = round(self.clock() - started, 2)
            log.info("model beside %s: %s", yml, model)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("making the model beside %s failed", yml)
            model = {"made": False, "why": f"{type(e).__name__}: {e}"}
        finally:
            self.state, self.busy = "idle", False
        if self.last is not None and self.last.get("t") == "done":
            self.last["model"] = model

    @staticmethod
    def _tell(hooks: list, *args) -> None:
        for hook in hooks:
            try:
                hook(*args)
            except Exception:  # noqa: BLE001  the map is made and current: a listener's trouble is its own
                log.exception("a listener of the new map failed")

    def _end(self, result: dict) -> dict:
        self.last = result | {"at": round(time.time(), 3)}
        return result


def _json_line(line: bytes) -> dict:
    try:
        msg = json.loads(line)
    except (ValueError, RecursionError):
        raise Refused("the header is not JSON") from None
    if not isinstance(msg, dict):
        raise Refused(f'the header must be {{"v":{VERSION},"t":"scan",...}}')
    return msg


async def _say(writer: asyncio.StreamWriter, msg: dict) -> None:
    writer.write(json.dumps({"v": VERSION} | msg, separators=(",", ":")).encode() + b"\n")
    await asyncio.wait_for(writer.drain(), 10)


# --- the routes -------------------------------------------------------------------

PRIVATE = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}


def mount(app: FastAPI, ctx, scan: PhoneScan | None) -> None:
    """/api/scan and the current map's cells and picture, behind ctx.guard. scan.start/close go into ctx's lifespan lists.

    ctx is the app's PanelContext (app.state.panel): its guard, and the startup and
    shutdown lists create_app's lifespan runs. Call this after create_app.
    """
    links = getattr(app.state, "links", None)
    if links is not None:
        links.scan = scan  # /api/links: the scan listener
    if scan is not None:
        scan.inbox = getattr(app.state, "offline_interviews", None)  # voice.mount made it: the phone's interviews come by this port
        ctx.startup.append(scan.start)
        ctx.shutdown.append(scan.close)

        # The panel takes each new map and its model by itself: the twin, the cloud, the model, the page.
        def take_map(map_file: Path, floor_map: dict) -> None:
            ctx.use_map(map_file, floor_map)
            ctx.emit("map.changed", {"map": floor_map["name"], "version": ctx.map_version, "from": "phone scan"})

        def take_model(map_file: Path) -> None:
            if ctx.map_file == map_file:
                ctx.model_changed()

        scan.on_map.append(take_map)
        scan.on_model.append(take_model)

    @app.get("/api/scan")
    async def scan_state(request: Request) -> dict:
        """The upload and the map job, and the current map ({"scan": null} without --phone-scan)."""
        ctx.guard(request)
        return {"scan": scan.snapshot() if scan else None}

    def current(request: Request) -> CurrentMap:
        ctx.guard(request)
        if scan is None or scan.current.map is None:
            raise HTTPException(404, "no map from the phone yet")
        return scan.current

    @app.get("/api/scan/map/cells")
    async def scan_cells(request: Request) -> Response:
        """As /api/map/cells, for the current map: one byte for each cell, the top row first."""
        c = current(request)
        return Response(c.cells_gz, media_type="application/octet-stream", headers={**PRIVATE, "Content-Encoding": "gzip"})

    @app.get("/api/scan/map/image")
    async def scan_image(request: Request) -> FileResponse:
        return FileResponse(current(request).map["file"], media_type="image/png", headers=PRIVATE)
