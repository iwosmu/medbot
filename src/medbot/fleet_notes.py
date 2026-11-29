"""Consent-based, robot-scoped operator notes with frozen inputs and optional Gemini drafts."""

import asyncio
import base64
import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import fleet_partners as partners
from .fleet_sites import SITES

PERIOD_SECONDS = 60
LIST_LIMIT = 50
PIXEL_LIMIT = 16_777_216
ACCOUNT_LABEL = "Submitted encounter account with source attribution"
NOTE_PROVENANCE = (
    "The notebook preserves the submitted account with its source labels and the note model's "
    "interpretation of any selected frame. A quoted staged ASR reply or a whole-video observation "
    "in the account is attributed to its named source. Separate media and transcripts may exist. "
    "This notebook entry alone does not independently verify them."
)
TABLE = """
CREATE TABLE IF NOT EXISTS mission_notes (
    id INTEGER PRIMARY KEY, mission TEXT NOT NULL, robot TEXT NOT NULL, created_at TEXT NOT NULL,
    periodic INTEGER NOT NULL, fingerprint TEXT NOT NULL, inputs TEXT NOT NULL, result TEXT,
    UNIQUE(mission, robot, fingerprint)
)
"""
EVENT_KINDS = (
    "mission_started",
    "stop_commanded",
    "drive_commanded",
    "navigation_commanded",
    "position_observed",
    "position_estimated",
    "tracking_available",
    "tracking_stale",
    "camera_view_started",
    "camera_view_ended",
    "simulated_goal",
    "simulated_arrived",
    "simulated_search_started",
    "simulated_person_found",
    "simulated_person_reported",
    "simulated_search_completed",
    "simulated_search_stopped",
    "exercise_dialogue",
    "camera_clip_saved",
    "camera_ready",
    "camera_unavailable",
    "handoff_reviewed",
)


class NoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    consent: bool
    periodic: bool = False
    objective: str | None = Field(default=None, min_length=1, max_length=240)
    conversation_outcome: str | None = Field(default=None, min_length=1, max_length=400)
    source: Literal["station_camera", "local_recording", "upload"] | None = None
    image_base64: str | None = Field(default=None, min_length=1, max_length=1_333_336)
    retry_note_id: int | None = Field(default=None, gt=0, le=2**63 - 1)


def _jpeg(encoded):
    try:
        original = base64.b64decode(encoded, validate=True)
        if (
            len(original) > partners.MAX_JPEG_BYTES
            or not original.startswith(b"\xff\xd8\xff")
            or not original.endswith(b"\xff\xd9")
        ):
            raise ValueError()
        try:
            from PIL import Image, ImageOps
        except ImportError:
            # The slim preview also runs on Macs with FFmpeg and no Python imaging package.
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                raise HTTPException(
                    503, "Install the project's Pillow dependency to attach a frame."
                )
            process = subprocess.run(
                [
                    ffmpeg,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-xerror",
                    "-protocol_whitelist",
                    "pipe",
                    "-max_pixels",
                    str(PIXEL_LIMIT),
                    "-f",
                    "image2pipe",
                    "-c:v",
                    "mjpeg",
                    "-i",
                    "pipe:0",
                    "-frames:v",
                    "1",
                    "-map_metadata",
                    "-1",
                    "-vf",
                    "scale=w='min(1280,iw)':h='min(1280,ih)':force_original_aspect_ratio=decrease",
                    "-q:v",
                    "5",
                    "-c:v",
                    "mjpeg",
                    "-f",
                    "image2pipe",
                    "pipe:1",
                ],
                input=original,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=10,
            )
            jpeg = process.stdout
        else:
            with Image.open(io.BytesIO(original), formats=["JPEG"]) as image:
                if image.width * image.height > PIXEL_LIMIT:
                    raise ValueError()
                image = ImageOps.exif_transpose(image).convert("RGB")
                image.thumbnail((1280, 1280))
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=80)
                jpeg = buffer.getvalue()
        if not 0 < len(jpeg) <= partners.MAX_JPEG_BYTES:
            raise ValueError()
        return jpeg, hashlib.sha256(original).hexdigest()
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError):
        raise HTTPException(
            422, "Choose a valid JPEG of up to 1 MB and 16 megapixels."
        ) from None
    except Exception as error:
        # Pillow raises a dedicated decode-bomb exception before exposing the JPEG dimensions.
        if type(error).__name__ == "DecompressionBombError":
            raise HTTPException(
                422, "The selected frame exceeds the pixel limit."
            ) from None
        raise


def _public(row):
    inputs = json.loads(row["inputs"])
    result = json.loads(row["result"]) if row["result"] else {}
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "periodic": bool(row["periodic"]),
        "status": "ready" if result else "pending",
        "objective": inputs["objective"],
        "conversation_outcome": inputs["conversation_outcome"],
        "frame_source": inputs["frame_source"],
        "evidence": inputs["evidence"],
        "summary": result.get("summary"),
        "model": result.get("model"),
        "source_ids": result.get("source_ids", []),
        "unknowns": result.get("unknowns", []),
    }


def _exists(db, table):
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def _finished(db, mission, robot):
    return _exists(db, "drill_reviews") and bool(
        db.execute(
            "SELECT 1 FROM drill_reviews WHERE mission=? AND robot=?", (mission, robot)
        ).fetchone()
    )


def _frame_label(source):
    return (
        f"Selected frame ({source}, operator label). The notebook saves its fingerprint "
        "and the model's available description. A separately saved clip has its own record."
    )


def _account_label(text):
    old = "Operator-reported conversation outcome (no transcript)"
    if text.startswith((old + ":", old + " from ")):
        return ACCOUNT_LABEL + text[len(old):]
    return text


def review_note_provenance(evidence):
    """Relabel only boilerplate in a review copy of a frozen record; preserve submitted and generated text."""
    updated = dict(evidence)
    legacy_basis = (
        "Operator-reported statements and model interpretations require confirmation; "
        "no independent transcript or confidence score."
    )
    for key, note in evidence.items():
        if not (key.startswith("N") and key[1:].isdigit() and key != "N0" and isinstance(note, dict)):
            continue
        new_note = dict(note)
        if note.get("confidence_basis") == legacy_basis:
            new_note["confidence_basis"] = NOTE_PROVENANCE
        if "cited_evidence" in note:
            cites = dict(note["cited_evidence"])
            source = note.get("operator_selected_frame_source")
            legacy_frame = f"Explicitly selected frame ({source}), as labelled by the operator. Camera pixels are not retained."
            for ref, text in cites.items():
                if ref == "F1" and source and text == legacy_frame:
                    cites[ref] = _frame_label(source)
                elif ref.startswith("O"):
                    cites[ref] = _account_label(text)
            new_note["cited_evidence"] = cites
        updated[key] = new_note
    return updated


def notes_evidence(db, mission, robot):
    """Read a bounded sample inside the caller's mission-freeze transaction, including older databases."""
    counts = {
        "total": 0,
        "ready": 0,
        "pending": 0,
        "objective": None,
        "objective_at": None,
    }
    evidence = {"N0": counts}
    if not _exists(db, "mission_notes"):
        return evidence
    where = (mission, robot)
    cur = db.cursor()
    cur.row_factory = sqlite3.Row
    total, ready = cur.execute(
        "SELECT COUNT(*),COUNT(result) FROM mission_notes WHERE mission=? AND robot=?",
        where,
    ).fetchone()
    counts.update(total=total, ready=ready, pending=total - ready)
    if not total:
        return evidence
    objective = cur.execute(
        "SELECT json_extract(inputs,'$.objective'),created_at FROM mission_notes WHERE mission=? AND robot=? "
        "AND json_extract(inputs,'$.objective') IS NOT NULL ORDER BY id DESC LIMIT 1",
        where,
    ).fetchone()
    if objective:
        counts.update(objective=objective[0], objective_at=objective[1])
    # Whole literal queries: every value is a bound parameter (the CI semgrep check, sqlalchemy-execute-raw-query).
    first = cur.execute(
        "SELECT * FROM mission_notes WHERE mission=? AND robot=? ORDER BY id LIMIT 1", where
    ).fetchone()
    latest = cur.execute(
        "SELECT * FROM mission_notes WHERE mission=? AND robot=? ORDER BY id DESC LIMIT 4", where
    ).fetchall()
    human = cur.execute(
        "SELECT * FROM mission_notes WHERE mission=? AND robot=? "
        "AND json_extract(inputs,'$.conversation_outcome') IS NOT NULL ORDER BY id DESC LIMIT 1",
        where,
    ).fetchone()
    sample = {r["id"]: r for r in (first, *latest, human) if r}
    counts.update(
        sampled=len(sample),
        sampling="First, latest four, and latest operator-reported conversation outcome.",
    )
    for i, key in enumerate(sorted(sample), 1):
        item = _public(sample[key])
        evidence[f"N{i}"] = {
            "note_id": key,
            "created_at": item["created_at"],
            "status": item["status"],
            "operator_objective": item["objective"],
            "operator_reported_conversation_outcome": item["conversation_outcome"],
            "operator_selected_frame_source": item["frame_source"],
            "model": item["model"],
            "draft_summary": (item["summary"] or "")[:500],
            "unresolved": item["unknowns"][:2],
            "cited_evidence": {
                k: item["evidence"][k][:180]
                for k in item["source_ids"][:6]
                if k in item["evidence"]
            },
            "confidence_basis": NOTE_PROVENANCE,
        }
    return review_note_provenance(evidence)


class MissionNotes:
    def __init__(self, fleet):
        self.fleet = fleet
        self.uri = fleet.recorder.db.absolute().as_uri() + "?mode=rw"

    @contextmanager
    def db(self):
        try:
            with closing(sqlite3.connect(self.uri, uri=True, timeout=2.0)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute(TABLE)
                yield db
        except (sqlite3.Error, OSError):
            raise HTTPException(503, "Mission note storage is unavailable.") from None

    def grant(self, req, robot):
        self.fleet.require_robot(req, robot)
        return self.fleet.auth.robot_grant(req, robot)

    def recheck(self, req, robot, mission, grant):
        if (
            not grant
            or self.grant(req, robot) != grant
            or self.fleet.missions[robot] != mission
        ):
            raise HTTPException(403, "Verify access to this robot again.")

    def listing(self, mission, robot):
        with self.db() as db:
            db.execute("BEGIN")
            total = db.execute(
                "SELECT COUNT(*) FROM mission_notes WHERE mission=? AND robot=?",
                (mission, robot),
            ).fetchone()[0]
            rows = db.execute(
                "SELECT * FROM mission_notes WHERE mission=? AND robot=? ORDER BY id DESC LIMIT ?",
                (mission, robot, LIST_LIMIT),
            )
            return {
                "mission_id": mission,
                "notes": list(reversed([_public(row) for row in rows])),
                "total": total,
                "period_seconds": PERIOD_SECONDS,
                "finished": _finished(db, mission, robot),
            }

    async def read(self, robot_id: str, request: Request):
        grant = self.grant(request, robot_id)
        mission = self.fleet.missions[robot_id]
        result = await asyncio.to_thread(self.listing, mission, robot_id)
        self.recheck(request, robot_id, mission, grant)
        return result

    def prepare(self, mission, robot, body, image_hash):
        scope = (mission, robot)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if _finished(db, mission, robot):
                raise HTTPException(409, "This mission is finished.")
            if body.retry_note_id is not None:
                row = db.execute(
                    "SELECT * FROM mission_notes WHERE mission=? AND robot=? AND id=?",
                    (*scope, body.retry_note_id),
                ).fetchone()
                if not row:
                    raise HTTPException(404, "Unknown note for this mission and robot.")
                inputs = json.loads(row["inputs"])
                if row["result"]:
                    return "saved", row, None
                if (inputs["frame_hash"], inputs["frame_source"]) != (
                    image_hash,
                    body.source,
                ):
                    raise HTTPException(
                        409,
                        "Retry with the same selected frame and source. The notebook uses the saved frame fingerprint.",
                    )
                return "generate", row, None

            now = datetime.now(UTC)
            if body.periodic:
                last = db.execute(
                    "SELECT created_at FROM mission_notes WHERE mission=? AND robot=? AND periodic=1 ORDER BY id DESC LIMIT 1",
                    scope,
                ).fetchone()
                if (
                    last
                    and (now - datetime.fromisoformat(last[0])).total_seconds()
                    < PERIOD_SECONDS
                ):
                    return "skipped", None, "Periodic cooldown"

            # Use committed, robot-scoped records. Reading a note must never itself create a new observation.
            marks = ",".join("?" for _ in EVENT_KINDS)
            telemetry = db.execute(
                f"SELECT body FROM events WHERE row_num IN (SELECT max(row_num) FROM events WHERE mission_id=? "
                f"AND json_extract(body,'$.robot_id')=? AND json_extract(body,'$.kind') IN ({marks}) "
                "GROUP BY json_extract(body,'$.kind')) ORDER BY row_num DESC LIMIT 6",
                (*scope, *EVENT_KINDS),
            ).fetchall()
            observations = []
            for label, value, field in (
                ("Operator-stated mission objective", body.objective, "objective"),
                (
                    ACCOUNT_LABEL,
                    body.conversation_outcome,
                    "conversation_outcome",
                ),
            ):
                if value:
                    observations.append(f"{label}: {value}")
                else:
                    # Keep the latest human statements identifiable in subsequent periodic notes.
                    previous = db.execute(
                        "SELECT created_at,json_extract(inputs,?) FROM mission_notes WHERE mission=? AND robot=? "
                        "AND json_extract(inputs,?) IS NOT NULL ORDER BY id DESC LIMIT 1",
                        ("$." + field, *scope, "$." + field),
                    ).fetchone()
                    if previous:
                        observations.append(
                            f"{label} from {previous[0]}: {previous[1]}"[:500]
                        )
            for item in reversed(telemetry):
                row = json.loads(item["body"])
                metrics = ", ".join(
                    f"{k}={row[k]}"
                    for k in ("x", "y", "z", "vx", "vy", "yaw")
                    if row.get(k) is not None
                )
                observations.append(
                    f"Gateway event {row['captured_at']}: {row['kind']} ({row['source']}) {metrics}".strip()[
                        :500
                    ]
                )
            venue = self.fleet.recorder.venue_research_at_finish(db, mission, robot)
            sources = [
                {
                    "id": f"S{i}",
                    "url": r["url"],
                    "title": r["title"],
                    "snippet": r["quoted_excerpt"],
                    "kind": r.get("category"),
                    "published_at": r.get("page_publication_date"),
                }
                for i, r in enumerate(
                    (
                        r
                        for key, r in venue.items()
                        if key != "R0"
                        and r.get("url")
                        and r.get("title")
                        and r.get("quoted_excerpt")
                    ),
                    1,
                )
                if i <= 5
            ]
            if not observations and not sources and not body.source:
                return "skipped", None, "No mission evidence yet"
            refs = {f"O{i}": value for i, value in enumerate(observations, 1)}
            refs.update(
                {
                    s["id"]: (
                        "Published venue information: " + s["title"] + " " + s["url"]
                    )[:500]
                    for s in sources
                }
            )
            if body.source:
                refs["F1"] = _frame_label(body.source)
            inputs = {
                "venue": venue.get("R0", {}).get("venue") or SITES[robot].location,
                "objective": body.objective,
                "conversation_outcome": body.conversation_outcome,
                "frame_source": body.source,
                "frame_hash": image_hash,
                "observations": observations,
                "sources": sources,
                "evidence": refs,
            }
            packed = json.dumps(inputs, ensure_ascii=False, sort_keys=True)
            fingerprint = hashlib.sha256(packed.encode()).hexdigest()
            duplicate = db.execute(
                "SELECT * FROM mission_notes WHERE mission=? AND robot=? AND fingerprint=?",
                (*scope, fingerprint),
            ).fetchone()
            if duplicate:
                if body.periodic:
                    return "skipped", None, "Unchanged evidence"
                return (
                    ("saved" if duplicate["result"] else "pending"),
                    duplicate,
                    "Matching note already saved",
                )
            cur = db.execute(
                "INSERT INTO mission_notes(mission,robot,created_at,periodic,fingerprint,inputs) VALUES(?,?,?,?,?,?)",
                (
                    *scope,
                    now.isoformat(timespec="milliseconds"),
                    int(body.periodic),
                    fingerprint,
                    packed,
                ),
            )
            return (
                "generate",
                db.execute(
                    "SELECT * FROM mission_notes WHERE id=?", (cur.lastrowid,)
                ).fetchone(),
                None,
            )

    def complete(self, mission, robot, note_id, result):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if _finished(db, mission, robot):
                raise HTTPException(409, "This mission is finished.")
            changed = db.execute(
                "UPDATE mission_notes SET result=? WHERE mission=? AND robot=? AND id=? AND result IS NULL",
                (json.dumps(result), mission, robot, note_id),
            ).rowcount
            if changed:
                self.fleet.recorder.store_note_event(db, mission, robot, note_id)
            return _public(
                db.execute(
                    "SELECT * FROM mission_notes WHERE mission=? AND robot=? AND id=?",
                    (mission, robot, note_id),
                ).fetchone()
            )

    async def write(self, robot_id: str, request: Request):
        grant = self.grant(request, robot_id)
        mission = self.fleet.missions[robot_id]
        try:
            body = NoteInput.model_validate_json(
                await self.fleet.bounded_body(request, 1_341_000)
            )
        except ValidationError:
            raise HTTPException(422, "Invalid mission note input.") from None
        if not body.consent:
            raise HTTPException(
                400, "Explicit consent is required to generate a mission note."
            )
        if bool(body.image_base64) != bool(body.source):
            raise HTTPException(422, "Supply both the selected JPEG and its source.")
        if body.retry_note_id and (
            body.periodic or body.objective or body.conversation_outcome
        ):
            raise HTTPException(
                422,
                "Retry the stored note without new objective or conversation fields.",
            )
        jpeg, image_hash = (
            await asyncio.to_thread(_jpeg, body.image_base64)
            if body.image_base64
            else (None, None)
        )
        # Finishing takes this same lock, so its evidence snapshot cannot miss a note mid-generation.
        async with self.fleet.drill_reports._locks[robot_id]:
            self.recheck(request, robot_id, mission, grant)
            if self.fleet.drill_reports.finished(robot_id):
                raise HTTPException(409, "This mission is finished.")
            status, row, reason = await asyncio.to_thread(
                self.prepare, mission, robot_id, body, image_hash
            )
            self.recheck(request, robot_id, mission, grant)
            response = {"status": status, "mission_id": mission}
            if reason:
                response["reason"] = reason
            if row:
                response["note"] = _public(row)
            if status != "generate":
                return response
            inputs = json.loads(row["inputs"])
            try:
                result = await partners.logistics_brief(
                    inputs.get("venue") or SITES[robot_id].location,
                    [_account_label(value) for value in inputs["observations"]],
                    inputs["sources"],
                    image_jpeg=jpeg,
                )
            except partners.PartnerError as error:
                self.recheck(request, robot_id, mission, grant)
                return {
                    **response,
                    "status": "pending",
                    "reason": f"Inputs saved. Gemini draft unavailable ({error.status_code}).",
                }
            self.recheck(request, robot_id, mission, grant)
            note = await asyncio.to_thread(
                self.complete, mission, robot_id, row["id"], result
            )
            self.fleet.recorder.wake_exporter()
            self.recheck(request, robot_id, mission, grant)
            return {"status": "saved", "note": note, "mission_id": mission}


def mount_notes(app, fleet):
    notes = fleet.notes = MissionNotes(fleet)
    path = "/api/fleet/{robot_id}/notes"
    app.get(path)(notes.read)
    app.post(path)(notes.write)
    return notes
