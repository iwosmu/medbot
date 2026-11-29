"""Publish a reviewed exercise logistics brief to the signed-in mission workspace."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from time import monotonic, time_ns
from uuid import NAMESPACE_URL, uuid5

from fastapi import FastAPI, HTTPException, Request

from .fleet_notes import _exists, _finished
from .fleet_partners import HANDOFF_SOURCE_LIMIT, HANDOFF_SUMMARY_LIMIT, _public_link

DRAFT_TTL = 300
MAX_DRAFTS = 64
HISTORY_PAGE = 12


@dataclass
class Draft:
    owner: bytes
    robot: str
    mission: str
    issued_ns: int
    expires: float
    brief: dict
    timer: asyncio.TimerHandle
    correlation_id: str | None
    robot_grant: str | None
    cited_records: dict | None


def _snapshot(generated: dict, sources: list[dict]) -> dict:
    # Copy a narrow set of fields: draft responses can also carry raw observations.
    summary = generated.get("summary")
    unknowns = generated.get("unknowns")
    ids = generated.get("source_ids")
    if not (
        isinstance(summary, str)
        and 1 <= len(summary) <= HANDOFF_SUMMARY_LIMIT
        and isinstance(unknowns, list)
        and len(unknowns) <= 6
        and all(isinstance(item, str) and len(item) <= 350 for item in unknowns)
        and isinstance(ids, list)
        and 1 <= len(ids) <= HANDOFF_SOURCE_LIMIT
        and all(
            isinstance(item, str)
            and re.fullmatch(r"(?:S[1-5]|[AO](?:[1-9]|1[0-2])|F1)", item)
            for item in ids
        )
    ):
        raise HTTPException(502, "The generated exercise brief is incomplete.")
    references = [
        {"id": s["id"], "title": s["title"], "url": s["url"]}
        for s in sources[:5]
        if s.get("id") in ids
        and _public_link(s.get("url"))
        and isinstance(s.get("title"), str)
        and 1 <= len(s["title"]) <= 200
    ]
    result = {
        "summary": summary,
        "unknowns": list(unknowns),
        "source_ids": list(ids),
        "sources": references,
    }
    if isinstance(generated.get("model"), str) and len(generated["model"]) <= 100:
        result["model"] = generated["model"]
    researched_at = generated.get("researched_at")
    if isinstance(researched_at, str) and 0 < len(researched_at) <= 40:
        try:
            stamp = datetime.fromisoformat(researched_at)
        except ValueError:
            pass
        else:
            if stamp.tzinfo is not None and researched_at[10:11] == "T":
                result["researched_at"] = researched_at
    return result


class FleetHandoffs:
    def __init__(self, fleet):
        self.fleet = fleet
        self._drafts: dict[str, Draft] = {}
        self._last_issue = 0
        self._locks = {robot: asyncio.Lock() for robot in fleet.missions}
        # FleetRecorder creates this owner-only file during application startup.
        self._db_uri = fleet.recorder.db.absolute().as_uri() + "?mode=rw"

    def _owner(self, request: Request) -> bytes:
        return sha256(request.cookies[self.fleet.auth.cookie_name].encode()).digest()

    def draft(
        self,
        request: Request,
        robot_id: str,
        generated: dict,
        sources: list[dict],
        correlation_id: str | None = None,
        *,
        robot_grant: str | None = None,
        evidence: dict | None = None,
    ) -> str:
        self.fleet.require_app(request)
        if robot_id not in self.fleet.missions:
            raise HTTPException(404, "Unknown robot.")
        brief = _snapshot(generated, sources)
        if len(self._drafts) >= MAX_DRAFTS:
            self._drafts.pop(next(iter(self._drafts))).timer.cancel()
        identifier = secrets.token_urlsafe(24)
        self._last_issue = max(time_ns(), self._last_issue + 1)
        timer = asyncio.get_running_loop().call_later(
            DRAFT_TTL, self._drafts.pop, identifier, None
        )
        self._drafts[identifier] = Draft(
            self._owner(request),
            robot_id,
            self.fleet.missions[robot_id],
            self._last_issue,
            monotonic() + DRAFT_TTL,
            brief,
            timer,
            correlation_id,
            robot_grant,
            evidence,
        )
        return identifier

    def _mission_lock(self, robot):
        reports = getattr(self.fleet, "drill_reports", None)
        return reports._locks[robot] if reports else self._locks[robot]

    @staticmethod
    def _revision_id(robot, mission, issued):
        return uuid5(NAMESPACE_URL, f"medbot:handoff/{robot}/{mission}/{issued}").hex

    def _legacy(self, db, mission, robot):
        if _exists(db, "approved_handoffs"):
            row = db.execute(
                "SELECT issued_ns, brief FROM approved_handoffs WHERE mission_id=?",
                (mission,),
            ).fetchone()
            if row:
                record = json.loads(row[1])
                if record["robot_id"] == robot:
                    record.setdefault(
                        "revision_id", self._revision_id(robot, mission, row[0])
                    )
                    return row[0], record
        return None

    @staticmethod
    def _unpack(brief, receipt_at):
        record = json.loads(brief)
        if receipt_at:
            record["receipt"] = {
                "recorded_at": receipt_at,
                "source": "operator_reported_readback",
            }
        return record

    def _history(self, mission, robot, limit, before=None):
        with closing(sqlite3.connect(self._db_uri, uri=True, timeout=2)) as db:
            db.execute("BEGIN")
            if _exists(db, "handoff_revisions"):
                cursor = None
                if before:
                    row = db.execute(
                        "SELECT issued_ns FROM handoff_revisions WHERE mission=? AND robot=? AND revision_id=?",
                        (mission, robot, before),
                    ).fetchone()
                    if not row:
                        return []
                    cursor = row[0]
                rows = db.execute(
                    """SELECT brief, receipt_at FROM handoff_revisions WHERE mission=? AND robot=?
                    AND (? IS NULL OR issued_ns < ?) ORDER BY issued_ns DESC LIMIT ?""",
                    (mission, robot, cursor, cursor, limit),
                ).fetchall()
                if rows or before:
                    return [self._unpack(*row) for row in rows]
            legacy = self._legacy(db, mission, robot)
            return [legacy[1]] if legacy and not before else []

    async def approved(self, robot_id: str) -> dict | None:
        if robot_id not in self.fleet.missions:
            raise HTTPException(404, "Unknown robot.")
        try:
            rows = await asyncio.to_thread(
                self._history, self.fleet.missions[robot_id], robot_id, 1
            )
        except (sqlite3.Error, ValueError):
            raise HTTPException(
                503, "Approved handoff storage is unavailable."
            ) from None
        return rows[0] if rows else None

    async def history(
        self,
        robot_id: str,
        request: Request,
        mission_id: str | None = None,
        before: str | None = None,
    ):
        self.fleet.require_robot(request, robot_id)
        grant = self.fleet.auth.robot_grant(request, robot_id)
        mission = mission_id or self.fleet.missions[robot_id]
        if len(mission) > 128 or (before and not re.fullmatch(r"[0-9a-f]{32}", before)):
            raise HTTPException(422, "Invalid mission or revision.")
        try:
            rows = await asyncio.to_thread(
                self._history, mission, robot_id, HISTORY_PAGE + 1, before
            )
        except (sqlite3.Error, ValueError):
            raise HTTPException(503, "Handoff history is unavailable.") from None
        self.fleet.require_robot(request, robot_id)
        if self.fleet.auth.robot_grant(request, robot_id) != grant:
            raise HTTPException(403, "Robot verification changed.")
        return {
            "revisions": rows[:HISTORY_PAGE],
            "next_before": rows[HISTORY_PAGE - 1]["revision_id"]
            if len(rows) > HISTORY_PAGE
            else None,
        }

    def _cited(self, mission, robot, revision):
        with closing(sqlite3.connect(self._db_uri, uri=True, timeout=2)) as db:
            if _exists(db, "handoff_citations"):
                row = db.execute(
                    "SELECT evidence FROM handoff_citations WHERE mission=? AND robot=? AND revision_id=?",
                    (mission, robot, revision),
                ).fetchone()
                if row:
                    return json.loads(row[0])
        return None

    async def citations(
        self,
        robot_id: str,
        revision: str,
        request: Request,
        mission_id: str | None = None,
    ):
        self.fleet.require_robot(request, robot_id)
        grant = self.fleet.auth.robot_grant(request, robot_id)
        mission = mission_id or self.fleet.missions[robot_id]
        if len(mission) > 128 or not re.fullmatch(r"[0-9a-f]{32}", revision):
            raise HTTPException(422, "Invalid mission or revision.")
        try:
            records = await asyncio.to_thread(self._cited, mission, robot_id, revision)
        except (sqlite3.Error, ValueError):
            raise HTTPException(503, "Cited evidence is unavailable.") from None
        self.fleet.require_robot(request, robot_id)
        if self.fleet.auth.robot_grant(request, robot_id) != grant:
            raise HTTPException(403, "Robot verification changed.")
        if records is None:
            raise HTTPException(
                404, "No cited evidence snapshot exists for this revision."
            )
        return {"revision_id": revision, "evidence": records}

    def _prepare_revisions(self, db, mission, robot):
        db.execute("""CREATE TABLE IF NOT EXISTS handoff_revisions (
            mission TEXT NOT NULL, robot TEXT NOT NULL, revision_id TEXT NOT NULL,
            issued_ns INTEGER NOT NULL, correlation TEXT NOT NULL, brief TEXT NOT NULL,
            receipt_at TEXT, PRIMARY KEY(mission, robot, issued_ns),
            UNIQUE(mission, robot, revision_id)
        )""")
        # Preserve the last surviving approval from gateways predating revision history.
        latest = db.execute(
            """SELECT issued_ns, revision_id, correlation, brief, receipt_at FROM handoff_revisions
            WHERE mission=? AND robot=? ORDER BY issued_ns DESC LIMIT 1""",
            (mission, robot),
        ).fetchone()
        if not latest:
            legacy = self._legacy(db, mission, robot)
            if legacy:
                issued, record = legacy
                revision = record["revision_id"]
                brief = json.dumps(record, ensure_ascii=False)
                db.execute(
                    "INSERT INTO handoff_revisions VALUES (?, ?, ?, ?, ?, ?, NULL)",
                    (mission, robot, revision, issued, revision, brief),
                )
                latest = issued, revision, revision, brief, None
        return latest

    def _save(self, draft: Draft) -> tuple[dict, bool]:
        mission, robot = draft.mission, draft.robot
        with closing(sqlite3.connect(self._db_uri, uri=True, timeout=2)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest = self._prepare_revisions(db, mission, robot)
            if latest and latest[0] == draft.issued_ns:
                return self._unpack(*latest[3:]), False
            if latest and latest[0] > draft.issued_ns:
                raise HTTPException(
                    409, "A more recent exercise handoff has already been approved."
                )
            if _finished(db, mission, robot):
                raise HTTPException(409, "This mission's evidence is already frozen.")
            revision = self._revision_id(robot, mission, draft.issued_ns)
            correlation = draft.correlation_id or revision
            stamp = datetime.now(UTC)
            record = {
                **draft.brief,
                "status": "approved",
                "kind": "exercise_logistics",
                "mission_id": mission,
                "robot_id": robot,
                "revision_id": revision,
                "approved_at": stamp.isoformat(timespec="milliseconds"),
            }
            brief = json.dumps(record, ensure_ascii=False)
            db.execute(
                "INSERT INTO handoff_revisions VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (mission, robot, revision, draft.issued_ns, correlation, brief),
            )
            if draft.cited_records is not None:
                db.execute("""CREATE TABLE IF NOT EXISTS handoff_citations (
                    mission TEXT NOT NULL, robot TEXT NOT NULL, revision_id TEXT NOT NULL,
                    evidence TEXT NOT NULL, PRIMARY KEY(mission, robot, revision_id)
                )""")
                db.execute(
                    "INSERT INTO handoff_citations VALUES (?, ?, ?, ?)",
                    (
                        mission,
                        robot,
                        revision,
                        json.dumps(draft.cited_records, ensure_ascii=False),
                    ),
                )
            self.fleet.recorder.store_handoff_event(
                db, mission, robot, "handoff_reviewed", revision, correlation, stamp
            )
            return record, True

    def _receipt(self, mission, robot, revision):
        with closing(sqlite3.connect(self._db_uri, uri=True, timeout=2)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest = self._prepare_revisions(db, mission, robot)
            if not latest or latest[1] != revision:
                raise HTTPException(
                    409,
                    "Open the latest approved revision before recording a read-back.",
                )
            if latest[4]:
                return self._unpack(*latest[3:]), False
            if _finished(db, mission, robot):
                raise HTTPException(409, "This mission's evidence is already frozen.")
            stamp = datetime.now(UTC)
            recorded = stamp.isoformat(timespec="milliseconds")
            db.execute(
                "UPDATE handoff_revisions SET receipt_at=? WHERE mission=? AND robot=? AND revision_id=?",
                (recorded, mission, robot, revision),
            )
            self.fleet.recorder.store_handoff_event(
                db, mission, robot, "handoff_acknowledged", revision, latest[2], stamp
            )
            return self._unpack(latest[3], recorded), True

    async def acknowledge(self, robot_id: str, request: Request):
        self.fleet.require_robot(request, robot_id)
        grant = self.fleet.auth.robot_grant(request, robot_id)
        mission = self.fleet.missions[robot_id]
        try:
            data = json.loads(await self.fleet.bounded_body(request, 256))
            if not (
                isinstance(data, dict)
                and data.keys() == {"revision_id", "confirmed"}
                and data["confirmed"] is True
                and isinstance(data["revision_id"], str)
                and re.fullmatch(r"[0-9a-f]{32}", data["revision_id"])
            ):
                raise ValueError()
        except (UnicodeError, ValueError, RecursionError):
            raise HTTPException(
                422, "Confirm the receiving medic read back this revision."
            ) from None
        async with self._mission_lock(robot_id):
            self.fleet.require_robot(request, robot_id)
            if (
                self.fleet.auth.robot_grant(request, robot_id) != grant
                or self.fleet.missions[robot_id] != mission
            ):
                raise HTTPException(409, "The mission or its verification changed.")
            try:
                record, created = await asyncio.to_thread(
                    self._receipt, mission, robot_id, data["revision_id"]
                )
            except (sqlite3.Error, ValueError):
                raise HTTPException(
                    503, "Read-back could not be saved. Try again."
                ) from None
            if created:
                self.fleet.recorder.wake_exporter()
            return record

    async def approve(self, robot_id: str, request: Request) -> dict:
        self.fleet.require_app(request)
        if robot_id not in self.fleet.missions:
            raise HTTPException(404, "Unknown robot.")
        try:
            body = json.loads(await self.fleet.bounded_body(request, 256))
            if (
                not isinstance(body, dict)
                or body.keys() != {"draft_id"}
                or not isinstance(body["draft_id"], str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{32}", body["draft_id"])
            ):
                raise ValueError()
        except (UnicodeError, ValueError, RecursionError):
            raise HTTPException(422, "Select an exercise draft to approve.") from None
        async with self._mission_lock(robot_id):
            self.fleet.require_app(request)
            draft = self._drafts.get(body["draft_id"])
            if (
                not draft
                or draft.expires <= monotonic()
                or draft.robot != robot_id
                or draft.mission != self.fleet.missions[robot_id]
                or draft.owner != self._owner(request)
            ):
                raise HTTPException(
                    404, "Exercise draft is unavailable. Generate it again."
                )
            if draft.robot_grant is not None and (
                self.fleet.auth.robot_grant(request, robot_id) != draft.robot_grant
            ):
                raise HTTPException(
                    403, "Robot verification changed. Generate a new draft."
                )
            try:
                record, created = await asyncio.to_thread(self._save, draft)
            except (sqlite3.Error, ValueError):
                raise HTTPException(
                    503, "Approval could not be saved. Try again."
                ) from None
            if created:
                self.fleet.recorder.wake_exporter()
            return record


def mount_handoffs(app: FastAPI, fleet) -> FleetHandoffs:
    handoffs = FleetHandoffs(fleet)
    app.post("/api/fleet/{robot_id}/brief/approve")(handoffs.approve)
    app.post("/api/fleet/{robot_id}/brief/acknowledge")(handoffs.acknowledge)
    app.get("/api/fleet/{robot_id}/brief/history")(handoffs.history)
    app.get("/api/fleet/{robot_id}/brief/history/{revision}/evidence")(
        handoffs.citations
    )
    return handoffs
