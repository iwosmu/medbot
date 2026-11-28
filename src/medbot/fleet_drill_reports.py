"""Robot-scoped evidence, human decisions and Gemini reviews for fictional exercises."""

import asyncio
import base64
import binascii
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import fleet_partners as partners
from .fleet_sites import SITES, SimulatedLink

FRAME_BYTES = 256_000
VIDEO_BYTES = 2_000_000
CAPTURE_BODY_LIMIT = 4_100_000  # Four base64-encoded frames, one WebM and JSON framing.
TABLES = """
CREATE TABLE IF NOT EXISTS drill_encounter_reports (
    mission TEXT NOT NULL, robot TEXT NOT NULL, person TEXT NOT NULL, fingerprint TEXT NOT NULL,
    record TEXT NOT NULL, frames TEXT NOT NULL, video BLOB, PRIMARY KEY (mission, robot, person)
);
CREATE TABLE IF NOT EXISTS drill_reviews (
    mission TEXT NOT NULL, robot TEXT NOT NULL, finished_at TEXT NOT NULL,
    evidence TEXT NOT NULL, report TEXT, PRIMARY KEY (mission, robot)
);
CREATE INDEX IF NOT EXISTS drill_reviews_robot ON drill_reviews(robot, finished_at DESC);
"""


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Frame(_Input):
    at_ms: int = Field(ge=0, le=10_000)
    jpeg: str = Field(min_length=10, max_length=342_000)


class _Capture(_Input):
    drill_consent: bool
    frames: list[_Frame] = Field(default_factory=list, max_length=4)
    still_index: int = Field(default=0, ge=0, le=3)
    video_webm: str | None = Field(default=None, max_length=2_666_668)


class _Finish(_Input):
    drill_consent: bool
    mission_id: str | None = Field(default=None, max_length=96)


class _Decision(_Input):
    decision: Literal["request_drill_crew", "continue_observation"]


def _now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _decode(text, limit):
    try:
        raw = base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(422, "Invalid base64 camera capture.") from None
    if not 0 < len(raw) <= limit:
        raise HTTPException(422, "Camera capture is outside its byte limit.")
    return raw


def _valid_camera_jpeg(data: bytes) -> bool:
    """Read baseline/progressive JPEG frame dimensions before sending bounded browser captures."""
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        return False
    pos = 2
    found_frame = False
    while pos + 4 < len(data) and data[pos] == 255:
        while pos < len(data) and data[pos] == 255:
            pos += 1
        if pos + 3 >= len(data):
            return False
        marker = data[pos]
        length = int.from_bytes(data[pos + 1 : pos + 3], "big")
        end = pos + 1 + length
        if length < 2 or end > len(data) - 2:
            return False
        if marker in (0xC0, 0xC2):
            if found_frame or length < 11:
                return False
            height = int.from_bytes(data[pos + 4 : pos + 6], "big")
            width = int.from_bytes(data[pos + 6 : pos + 8], "big")
            if not (data[pos + 3] == 8 and 0 < width <= 1280 and 0 < height <= 1280):
                return False
            found_frame = True
        if (
            marker == 0xDA
        ):  # Start of compressed scan, never decompressed on the gateway.
            return found_frame and end < len(data) - 2
        pos = end
    return False


def _capture_media(body):
    if len(body.frames) < 2 or body.still_index >= len(body.frames):
        raise HTTPException(
            422, "Capture two to four camera samples and select one still."
        )
    times = [f.at_ms for f in body.frames]
    if times[0] != 0 or times != sorted(set(times)) or times[-1] < 300:
        raise HTTPException(
            422, "Camera timestamps must start at zero and span at least 300 ms."
        )
    frames = []
    for frame in body.frames:
        raw = _decode(frame.jpeg, FRAME_BYTES)
        if not _valid_camera_jpeg(raw):
            raise HTTPException(
                422, "Use JPEG camera frames up to 1280 pixels per side."
            )
        frames.append(frame.model_dump())
    video = _decode(body.video_webm, VIDEO_BYTES) if body.video_webm else None
    if video and not (
        video.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in video[:512]
    ):
        raise HTTPException(422, "Use a WebM recording from the simulator camera.")
    return frames, body.still_index, video


class DrillReports:
    def __init__(self, fleet):
        self.fleet = fleet
        self._uri = fleet.recorder.db.absolute().as_uri() + "?mode=rw"
        self._locks = {robot: asyncio.Lock() for robot in SITES}
        self._finished = set()

    def finished(self, robot_id):
        return self.fleet.missions.get(robot_id) in self._finished

    @contextmanager
    def _db(self):
        try:
            with closing(sqlite3.connect(self._uri, uri=True, timeout=2)) as db, db:
                db.executescript(TABLES)
                yield db
        except (OSError, sqlite3.Error):
            raise HTTPException(
                503, "Exercise evidence storage is unavailable."
            ) from None

    def _access(self, req, robot, *, control=True):
        if control:
            self.fleet.require_robot(req, robot)
        else:
            self.fleet.require_app(req)
        if robot not in SITES or not isinstance(
            self.fleet.drivers[robot].link, SimulatedLink
        ):
            raise HTTPException(404, "Choose a simulated robot for the exercise.")
        return self.fleet.auth.robot_grant(req, robot)

    def _recheck(self, req, robot, grant):
        if not grant or self._access(req, robot) != grant:
            raise HTTPException(403, "Verify the robot again to continue.")

    async def _body(self, req, model, limit=4096):
        try:
            return model.model_validate_json(await self.fleet.bounded_body(req, limit))
        except ValidationError:
            raise HTTPException(422, "Invalid exercise request.") from None

    def _read(self, mission, robot):
        with self._db() as db:
            records = db.execute(
                "SELECT person,record FROM drill_encounter_reports WHERE mission=? AND robot=?",
                (mission, robot),
            ).fetchall()
            row = db.execute(
                "SELECT finished_at,report FROM drill_reviews WHERE mission=? AND robot=?",
                (mission, robot),
            ).fetchone()
            previous = db.execute(
                "SELECT mission,finished_at,report FROM drill_reviews WHERE robot=? AND mission!=? "
                "ORDER BY finished_at DESC LIMIT 10",
                (robot, mission),
            ).fetchall()
        return {
            "mission_id": mission,
            "encounters": {person: json.loads(record) for person, record in records},
            "finished": bool(row),
            "finished_at": row[0] if row else None,
            "after_action": json.loads(row[1]) if row and row[1] else None,
            "previous": [
                {
                    "mission_id": key,
                    "finished_at": date,
                    "after_action": json.loads(report) if report else None,
                }
                for key, date, report in previous
            ],
        }

    async def read(
        self, robot_id: str, request: Request, mission_id: str | None = None
    ):
        self._access(request, robot_id, control=False)
        active = self.fleet.missions[robot_id]
        result = await asyncio.to_thread(self._read, mission_id or active, robot_id)
        if mission_id and mission_id != active and not result["finished"]:
            raise HTTPException(404, "Unknown completed exercise for this robot.")
        return result

    def _saved_capture(self, mission, robot, person):
        with self._db() as db:
            row = db.execute(
                "SELECT fingerprint,record,frames,video FROM drill_encounter_reports "
                "WHERE mission=? AND robot=? AND person=?",
                (mission, robot, person),
            ).fetchone()
        return (row[0], json.loads(row[1]), json.loads(row[2]), row[3]) if row else None

    def _store_capture(self, key, fingerprint, record, frames, video):
        with self._db() as db:
            db.execute(
                "INSERT OR REPLACE INTO drill_encounter_reports VALUES(?,?,?,?,?,?,?)",
                (*key, fingerprint, json.dumps(record), json.dumps(frames), video),
            )

    def _store_record(self, key, record):
        with self._db() as db:
            db.execute(
                "UPDATE drill_encounter_reports SET record=? WHERE mission=? AND robot=? AND person=?",
                (json.dumps(record), *key),
            )

    async def media(
        self, robot_id: str, mission: str, person: str, asset: str, request: Request
    ):
        self._access(request, robot_id)
        saved = await asyncio.to_thread(self._saved_capture, mission, robot_id, person)
        if saved:
            if asset == "clip" and saved[3]:
                return Response(
                    saved[3],
                    media_type="video/webm",
                    headers={"Cache-Control": "private, no-store"},
                )
            for index, frame in enumerate(saved[2]):
                if asset == f"frame-{index}":
                    return Response(
                        base64.b64decode(frame["jpeg"]),
                        media_type="image/jpeg",
                        headers={"Cache-Control": "private, no-store"},
                    )
        raise HTTPException(404, "Camera sample unavailable.")

    async def encounter(self, robot_id: str, person_id: str, request: Request):
        grant = self._access(request, robot_id)
        body = await self._body(request, _Capture, CAPTURE_BODY_LIMIT)
        if not body.drill_consent:
            raise HTTPException(
                400, "Confirm sharing this fictional encounter with Gemini."
            )
        media = await asyncio.to_thread(_capture_media, body) if body.frames else None
        if media is None and (body.video_webm or body.still_index):
            raise HTTPException(422, "Select frames for the new recording.")
        mission = self.fleet.missions[robot_id]
        key = (mission, robot_id, person_id)
        async with self._locks[robot_id]:
            self._recheck(request, robot_id, grant)
            if self.finished(robot_id):
                raise HTTPException(409, "This exercise has finished.")
            people = self.fleet.encounters.evidence(robot_id)
            actor = next(
                (p for p in people if p["id"] == person_id and p["turns"]), None
            )
            if actor is None:
                raise HTTPException(
                    409, "First approach the actor and complete a check-in."
                )
            saved = await asyncio.to_thread(self._saved_capture, *key)
            if media:
                # Only a fresh upload asserts that the camera can see this actor now.
                # Retrying a stored recording uses the original contact check.
                current_actor, twin = await self.fleet.encounters.locate(
                    request, robot_id, person_id
                )
                current_actor.require_contact(twin)
                frames, still, video = media
            elif saved:
                frames, still, video = saved[2], saved[1]["still_index"], saved[3]
            else:
                raise HTTPException(
                    422, "Record the simulated camera for this actor first."
                )
            evidence = {
                "A1": {
                    "fictional_actor": actor["name"],
                    "map_x": actor["x"],
                    "map_y": actor["y"],
                    "venue": SITES[robot_id].location,
                },
                **{f"D{i}": turn for i, turn in enumerate(actor["turns"], 1)},
            }
            attachments = []
            for i, frame in enumerate(frames):
                label = f"F{i + 1}"
                evidence[label] = f"Simulator camera at {frame['at_ms']} ms" + (
                    " (selected still)." if i == still else "."
                )
                attachments.append((label, "image/jpeg", frame["jpeg"]))
            if video:
                evidence["V1"] = "Recorded simulator camera clip from the same capture."
                attachments.append(
                    ("V1", "video/webm", base64.b64encode(video).decode("ascii"))
                )
            fingerprint = sha256(
                json.dumps([evidence, attachments], sort_keys=True).encode()
            ).hexdigest()
            if saved and saved[0] == fingerprint and saved[1]["status"] == "ready":
                return saved[1]
            url = f"/api/fleet/{robot_id}/drill/media/{mission}/{person_id}/"
            record = {
                "status": "pending",
                "mission_id": mission,
                "person_id": person_id,
                "decision": None,
                "still_index": still,
                "evidence": evidence,
                "captured_at": _now() if media else saved[1]["captured_at"],
                "media": {
                    "frames": [
                        {"at_ms": f["at_ms"], "url": url + f"frame-{i}"}
                        for i, f in enumerate(frames)
                    ],
                    "still_url": url + f"frame-{still}",
                    "video_url": url + "clip" if video else None,
                },
            }
            self._recheck(request, robot_id, grant)
            await asyncio.to_thread(
                self._store_capture, key, fingerprint, record, frames, video
            )
            if media and (not saved or saved[0] != fingerprint):
                self.fleet.emit(
                    robot_id,
                    "camera_drill_captured",
                    source="map_simulator",
                    correlation_id=person_id,
                    frame_count=len(frames),
                    duration_ms=frames[-1]["at_ms"],
                )
            self._recheck(request, robot_id, grant)
            generated = await partners.simulation_report(evidence, media=attachments)
            self._recheck(request, robot_id, grant)
            record.update(generated, status="ready", generated_at=_now())
            await asyncio.to_thread(self._store_record, key, record)
            self.fleet.emit(
                robot_id, "drill_encounter_reported", correlation_id=person_id
            )
            return record

    async def decision(self, robot_id: str, person_id: str, request: Request):
        grant = self._access(request, robot_id)
        body = await self._body(request, _Decision)
        key = (self.fleet.missions[robot_id], robot_id, person_id)
        async with self._locks[robot_id]:
            if self.finished(robot_id):
                raise HTTPException(409, "This exercise has finished.")
            saved = await asyncio.to_thread(self._saved_capture, *key)
            self._recheck(request, robot_id, grant)
            if not saved or saved[1]["status"] != "ready":
                raise HTTPException(409, "Review the generated encounter report first.")
            record = saved[1]
            if record["decision"] != body.decision:
                record.update(decision=body.decision, decided_at=_now())
                await asyncio.to_thread(self._store_record, key, record)
                self.fleet.emit(
                    robot_id,
                    "drill_crew_requested"
                    if body.decision == "request_drill_crew"
                    else "drill_observation_continued",
                    correlation_id=person_id,
                )
            return record

    def _contact_history(self, mission, robot):
        """Read every committed fictional turn, including encounters without a camera report."""
        with self._db() as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='exercise_dialogue' AND type='table'"
            ).fetchone():
                return {}
            rows = db.execute(
                "SELECT actor_id,turn,captured_at FROM exercise_dialogue WHERE mission_id=? AND robot_id=? "
                "ORDER BY captured_at,rowid",
                (mission, robot),
            ).fetchall()
        turns = {}
        for actor, turn, when in rows:
            turns.setdefault(actor, []).append(
                {**json.loads(turn), "recorded_at_utc": when}
            )
        return turns

    def _frozen(self, mission, robot):
        with self._db() as db:
            row = db.execute(
                "SELECT evidence,report FROM drill_reviews WHERE mission=? AND robot=?",
                (mission, robot),
            ).fetchone()
        return (
            (json.loads(row[0]), json.loads(row[1]) if row[1] else None)
            if row
            else None
        )

    def _freeze(self, mission, robot, evidence, finished_at):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            evidence = {
                **evidence,
                **self.fleet.recorder.venue_research_at_finish(db, mission, robot),
            }
            db.execute(
                "INSERT INTO drill_reviews(mission,robot,finished_at,evidence) VALUES(?,?,?,?)",
                (mission, robot, finished_at, json.dumps(evidence)),
            )
        return evidence

    def _save_review(self, mission, robot, report):
        with self._db() as db:
            db.execute(
                "UPDATE drill_reviews SET report=? WHERE mission=? AND robot=?",
                (json.dumps(report), mission, robot),
            )

    async def finish(self, robot_id: str, request: Request):
        grant = self._access(request, robot_id)
        body = await self._body(request, _Finish)
        if not body.drill_consent:
            raise HTTPException(400, "Confirm sharing the exercise record with Gemini.")
        active = self.fleet.missions[robot_id]
        mission = body.mission_id or active
        async with self._locks[robot_id]:
            frozen = await asyncio.to_thread(self._frozen, mission, robot_id)
            self._recheck(request, robot_id, grant)
            if frozen:
                evidence, report = frozen
                if report:
                    return report
            elif mission != active:
                raise HTTPException(404, "Unknown completed exercise for this robot.")
            else:
                async with self.fleet.encounters.locks[robot_id]:
                    finished_at = _now()
                    self._finished.add(mission)
                    try:
                        self.fleet.stop_finished_walk(robot_id)
                        local, cloud = await self.fleet.recorder.drill_metrics(
                            mission, robot_id
                        )
                        state = await asyncio.to_thread(self._read, mission, robot_id)
                        evidence = {
                            "T1": {
                                "exercise_finished_at": finished_at,
                                "site": SITES[robot_id].location,
                                "robot": robot_id,
                                **local,
                            },
                            "C1": cloud,
                        }
                        previous = next(
                            (
                                trial
                                for trial in state["previous"]
                                if trial["after_action"]
                            ),
                            None,
                        )
                        if previous:
                            prior = previous["after_action"]["evidence"]["T1"]
                            evidence["P1"] = {
                                "scope": "Previous completed exercise on this robot; compare only comparable counts.",
                                "finished_at": previous["finished_at"],
                                "counts": prior["counts"],
                            }
                        contacts = await asyncio.to_thread(
                            self._contact_history, mission, robot_id
                        )
                        names = {
                            p["id"]: p["name"]
                            for p in self.fleet.encounters.evidence(robot_id)
                        }
                        for i, (actor, turns) in enumerate(contacts.items(), 1):
                            item = state["encounters"].get(actor, {})
                            evidence[f"H{i}"] = {
                                "actor": names.get(actor, actor),
                                "staged_dialogue": turns,
                                "encounter_report": item.get("summary"),
                                "medic_decision": item.get("decision"),
                                "camera_samples": len(
                                    item.get("media", {}).get("frames", [])
                                ),
                                "video_recorded": bool(
                                    item.get("media", {}).get("video_url")
                                ),
                            }
                        self._recheck(request, robot_id, grant)
                        evidence = await asyncio.to_thread(
                            self._freeze, mission, robot_id, evidence, finished_at
                        )
                    except TimeoutError as exc:
                        self._finished.discard(mission)
                        raise HTTPException(
                            503,
                            "Mission events are still being written. Retry finishing the exercise.",
                        ) from exc
                    except (OSError, sqlite3.Error) as exc:
                        self._finished.discard(mission)
                        raise HTTPException(
                            503,
                            "Mission data could not be saved. Retry finishing the exercise.",
                        ) from exc
                    except BaseException:
                        self._finished.discard(mission)
                        raise
                self.fleet.emit(robot_id, "drill_finished")
            self._recheck(request, robot_id, grant)
            generated = await partners.simulation_report(evidence)
            self._recheck(request, robot_id, grant)
            report = {
                **generated,
                "evidence": evidence,
                "mission_id": mission,
                "status": "ready",
                "generated_at": _now(),
            }
            await asyncio.to_thread(self._save_review, mission, robot_id, report)
            self.fleet.recorder.record(mission, robot_id, "drill_debrief_ready")
            return report


def mount_drill_reports(app, fleet):
    reports = fleet.drill_reports = DrillReports(fleet)
    base = "/api/fleet/{robot_id}/drill"
    app.get(base + "/reports")(reports.read)
    app.post(base + "/encounters/{person_id}/report")(reports.encounter)
    app.post(base + "/encounters/{person_id}/decision")(reports.decision)
    app.post(base + "/finish")(reports.finish)
    app.get(base + "/media/{mission}/{person}/{asset}")(reports.media)
