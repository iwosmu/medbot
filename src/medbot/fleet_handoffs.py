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

from fastapi import FastAPI, HTTPException, Request

from .fleet_partners import HANDOFF_SOURCE_LIMIT, HANDOFF_SUMMARY_LIMIT, _public_link

DRAFT_TTL = 300
MAX_DRAFTS = 64
MAX_MISSIONS = 128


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
        )
        return identifier

    def _load(self, mission: str) -> dict | None:
        with closing(sqlite3.connect(self._db_uri, uri=True, timeout=1)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='approved_handoffs' AND type='table'"
            ).fetchone():
                return None
            row = db.execute(
                "SELECT brief FROM approved_handoffs WHERE mission_id=?", (mission,)
            ).fetchone()
            return json.loads(row[0]) if row else None

    async def approved(self, robot_id: str) -> dict | None:
        if robot_id not in self.fleet.missions:
            raise HTTPException(404, "Unknown robot.")
        try:
            return await asyncio.to_thread(self._load, self.fleet.missions[robot_id])
        except (sqlite3.Error, ValueError):
            raise HTTPException(
                503, "Approved handoff storage is unavailable."
            ) from None

    def _save(self, draft: Draft) -> tuple[dict, bool]:
        with closing(sqlite3.connect(self._db_uri, uri=True, timeout=1)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS approved_handoffs (
                mission_id TEXT PRIMARY KEY, issued_ns INTEGER NOT NULL, brief TEXT NOT NULL
            )""")
            previous = db.execute(
                "SELECT issued_ns, brief FROM approved_handoffs WHERE mission_id=?",
                (draft.mission,),
            ).fetchone()
            if previous and previous[0] == draft.issued_ns:
                return json.loads(previous[1]), False
            if previous and previous[0] > draft.issued_ns:
                raise HTTPException(
                    409, "A more recent exercise handoff has already been approved."
                )
            record = {
                **draft.brief,
                "status": "approved",
                "kind": "exercise_logistics",
                "mission_id": draft.mission,
                "robot_id": draft.robot,
                "approved_at": datetime.now(UTC).isoformat(),
            }
            db.execute(
                "INSERT OR REPLACE INTO approved_handoffs (mission_id, issued_ns, brief) VALUES (?, ?, ?)",
                (
                    draft.mission,
                    draft.issued_ns,
                    json.dumps(record, ensure_ascii=False),
                ),
            )
            db.execute(
                """DELETE FROM approved_handoffs WHERE mission_id IN (
                SELECT mission_id FROM approved_handoffs ORDER BY issued_ns DESC LIMIT -1 OFFSET ?
            )""",
                (MAX_MISSIONS,),
            )
            return record, True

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
            raise HTTPException(403, "Robot verification changed. Generate a new draft.")
        try:
            record, created = await asyncio.to_thread(self._save, draft)
        except (sqlite3.Error, ValueError):
            raise HTTPException(
                503, "Approval could not be saved. Try again."
            ) from None
        if created:
            self.fleet.recorder.record(
                draft.mission, robot_id, "handoff_reviewed", correlation_id=draft.correlation_id
            )
        return record


def mount_handoffs(app: FastAPI, fleet) -> FleetHandoffs:
    handoffs = FleetHandoffs(fleet)
    app.post("/api/fleet/{robot_id}/brief/approve")(handoffs.approve)
    return handoffs
