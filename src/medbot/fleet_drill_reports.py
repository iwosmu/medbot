"""Freeze a robot’s mission evidence for a repeatable, human-reviewed after-action report."""

import asyncio
import base64
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import fleet_partners as partners
from .fleet_handoff_context import mission_timing_evidence, submitted_accounts
from .fleet_notes import notes_evidence, review_note_provenance
from .fleet_sites import SITES

TABLES = """
CREATE TABLE IF NOT EXISTS drill_reviews (
    mission TEXT NOT NULL, robot TEXT NOT NULL, finished_at TEXT NOT NULL,
    evidence TEXT NOT NULL, report TEXT, PRIMARY KEY (mission, robot)
);
CREATE INDEX IF NOT EXISTS drill_reviews_robot ON drill_reviews(robot, finished_at DESC);
"""


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Finish(_Input):
    drill_consent: bool
    mission_id: str | None = Field(default=None, max_length=96)


def _now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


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

    def _access(self, req, robot):
        self.fleet.require_robot(req, robot)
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
            records = []
            # Retain read access to evidence captured by older simulator versions.
            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='drill_encounter_reports'"
            ).fetchone():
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
        grant = self._access(request, robot_id)
        active = self.fleet.missions[robot_id]
        result = await asyncio.to_thread(self._read, mission_id or active, robot_id)
        self._recheck(request, robot_id, grant)
        if mission_id and mission_id != active and not result["finished"]:
            raise HTTPException(404, "Unknown completed exercise for this robot.")
        return result

    def _saved_capture(self, mission, robot, person):
        with self._db() as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='drill_encounter_reports'"
            ).fetchone():
                return None
            row = db.execute(
                "SELECT fingerprint,record,frames,video FROM drill_encounter_reports "
                "WHERE mission=? AND robot=? AND person=?",
                (mission, robot, person),
            ).fetchone()
        return (row[0], json.loads(row[1]), json.loads(row[2]), row[3]) if row else None

    async def media(
        self, robot_id: str, mission: str, person: str, asset: str, request: Request
    ):
        grant = self._access(request, robot_id)
        saved = await asyncio.to_thread(self._saved_capture, mission, robot_id, person)
        self._recheck(request, robot_id, grant)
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

    def _freeze(self, mission, robot, evidence):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            # Commit the finish marker in the same local snapshot as the ledger,
            # private notebook and venue record. Writers which finish later
            # cannot slip a note past the event cutoff during the archive read.
            finished_at = _now()
            local = self.fleet.recorder.mission_event_evidence(db, mission, robot)
            timing = mission_timing_evidence(self.fleet, mission, robot, local)
            evidence = {
                **evidence,
                "T2": local.pop("timeline"),
                "T3": timing,
                "C1": {"database": "ClickHouse", "status": "pending comparison"},
            }
            del local["correlated_timings"]
            evidence["T1"] = {
                "exercise_finished_at": finished_at,
                "transport": timing["transport_mode"],
                "assigned_site": SITES[robot].location,
                "robot": robot,
                "committed_event_count": sum(local["counts"].values()),
                "distinct_event_kinds": len(local["counts"]),
                **local,
            }
            notes = notes_evidence(db, mission, robot)
            if notes["N0"]["total"]:
                accounts = submitted_accounts(db, mission, robot)
                if accounts["total_notes_with_field"]:
                    notes["T4"] = accounts
            evidence = {
                **evidence,
                **self.fleet.recorder.venue_research_at_finish(db, mission, robot),
                **notes,
            }
            db.execute(
                "INSERT INTO drill_reviews(mission,robot,finished_at,evidence) VALUES(?,?,?,?)",
                (mission, robot, finished_at, json.dumps(evidence)),
            )
        return evidence

    def _save_archive(self, mission, robot, evidence):
        with self._db() as db:
            db.execute(
                "UPDATE drill_reviews SET evidence=? WHERE mission=? AND robot=?",
                (json.dumps(evidence), mission, robot),
            )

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
            raise HTTPException(400, "Confirm sharing the mission record with Gemini.")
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
                self._finished.add(mission)
                try:
                    self.fleet.stop_finished_walk(robot_id)
                    await self.fleet.recorder.flush_mission_events()
                    state = await asyncio.to_thread(self._read, mission, robot_id)
                    evidence = {}
                    previous = next(
                        (trial for trial in state["previous"] if trial["after_action"]),
                        None,
                    )
                    if previous:
                        prior = previous["after_action"]["evidence"]["T1"]
                        evidence["P1"] = {
                            "scope": "Previous completed exercise on this robot; compare only comparable counts.",
                            "finished_at": previous["finished_at"],
                            "counts": prior["counts"],
                        }
                    handoff = await self.fleet.handoffs.approved(robot_id)
                    if handoff:
                        evidence["H1"] = {
                            "scope": "Medic-approved logistics handoff",
                            "summary": handoff["summary"],
                            "unknowns": handoff["unknowns"],
                            "approved_at": handoff.get("approved_at"),
                            "revision_id": handoff.get("revision_id"),
                            "receipt": handoff.get("receipt"),
                        }
                    self._recheck(request, robot_id, grant)
                    evidence = await asyncio.to_thread(
                        self._freeze, mission, robot_id, evidence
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
            if evidence.get("C1", {}).get("status") == "pending comparison":
                evidence["C1"] = await self.fleet.recorder.compare_archive(
                    mission, robot_id, dict(evidence["T1"])
                )
                self._recheck(request, robot_id, grant)
                await asyncio.to_thread(self._save_archive, mission, robot_id, evidence)
            generated = await partners.mission_review(review_note_provenance(evidence))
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
    app.post(base + "/finish")(reports.finish)
    app.get(base + "/media/{mission}/{person}/{asset}")(reports.media)
