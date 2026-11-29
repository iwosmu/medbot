"""Nonblocking MedBot telemetry. The edge stores observations, never executable commands."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import math
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx

from .fleet_mission_evidence import correlated_timings

try:
    import fcntl
except ImportError:  # The gateway still exports on platforms without POSIX locks.
    fcntl = None

log = logging.getLogger(__name__)
KINDS = frozenset(
    [
        "mission_started",
        "mission_ended",
        "robot_selected",
        "drive_commanded",
        "stop_commanded",
        "posture_toggle_commanded",
        "relay_heard",
        "relay_stale",
        "medic_requested",
        "medic_verified",
        "medic_denied",
        "medic_joined",
        "voice_input",
        "voice_output",
        "reference_requested",
        "reference_returned",
        "handoff_requested",
        "handoff_generation_started",
        "handoff_ready",
        "handoff_reviewed",
        "handoff_acknowledged",
        "mission_note_saved",
        "camera_drill_captured",
        "drill_encounter_reported",
        "drill_crew_requested",
        "drill_observation_continued",
        "drill_finished",
        "drill_debrief_ready",
        "camera_clip_saved",
        "camera_stream_sample",
        "camera_idle",
        "camera_ready",
        "camera_unavailable",
        "camera_view_started",
        "camera_view_ended",
        "position_observed",
        "position_estimated",
        "tracking_available",
        "tracking_limited",
        "tracking_waiting",
        "tracking_stale",
        "tracking_lying",
        "tracking_unplaced",
        "incident_created",
        "incident_updated",
        "incident_deleted",
        "navigation_engaged",
        "navigation_commanded",
        "navigation_released",
        "navigation_cancelled",
        "navigation_write_failed",
        "simulated_position",
        "simulated_goal",
        "simulated_goal_rejected",
        "simulated_stopped",
        "simulated_arrived",
        "simulated_search_started",
        "simulated_person_found",
        "simulated_person_reported",
        "simulated_search_completed",
        "simulated_search_stopped",
        "exercise_dialogue",
        "drive_rejected",
        "driver_connected",
        "driver_disconnected",
        "drive_timeout",
        "app_verified",
        "robot_verified",
        "provider_error",
    ]
)
# Ordered evidence for the medic. Position samples and repeated joystick inputs remain
# in the full telemetry ledger and its aggregates, independently of this bounded view.
TIMELINE_KINDS = (
    "mission_started", "robot_verified", "incident_created", "incident_updated", "incident_deleted",
    "reference_requested", "reference_returned", "simulated_search_started",
    "simulated_person_found", "simulated_person_reported", "simulated_search_completed",
    "simulated_search_stopped", "simulated_goal", "simulated_arrived", "simulated_goal_rejected",
    "simulated_stopped", "camera_drill_captured", "camera_clip_saved", "voice_input",
    "voice_output", "exercise_dialogue", "mission_note_saved",
    "handoff_requested", "handoff_generation_started", "handoff_ready", "handoff_reviewed", "handoff_acknowledged",
    "drill_encounter_reported", "drill_crew_requested", "drill_observation_continued",
    "drill_finished", "drill_debrief_ready", "mission_ended",
)
HANDOFF_KINDS = (
    "simulated_person_found", "simulated_person_reported", "exercise_dialogue",
    "simulated_search_started", "simulated_search_completed", "simulated_search_stopped",
    "simulated_arrived", "camera_clip_saved", "mission_note_saved", "handoff_reviewed", "handoff_acknowledged",
)
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,95}\Z")
TABLE = "medbot_fleet_events"
BATCH = 256
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    event_id UUID, mission_id String, robot_id LowCardinality(String),
    source LowCardinality(String), source_session UUID, source_seq UInt64,
    captured_at DateTime64(3, 'UTC'), ingested_at DateTime64(3, 'UTC') DEFAULT now64(3),
    kind LowCardinality(String), correlation_id Nullable(String),
    duration_ms Nullable(Float64), vx Nullable(Float64), vy Nullable(Float64),
    yaw Nullable(Float64), x Nullable(Float64), y Nullable(Float64), z Nullable(Float64),
    width Nullable(UInt32), height Nullable(UInt32), frame_count Nullable(UInt64)
) ENGINE = ReplacingMergeTree
ORDER BY (mission_id, robot_id, captured_at, event_id)
"""
LOCAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    row_num INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
    mission_id TEXT NOT NULL, captured_at TEXT NOT NULL, body TEXT NOT NULL,
    exported INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS by_mission ON events(mission_id, captured_at, row_num);
CREATE INDEX IF NOT EXISTS mission_starts ON events(mission_id, json_extract(body,'$.robot_id'), captured_at)
    WHERE json_extract(body,'$.kind') = 'mission_started';
CREATE INDEX IF NOT EXISTS pending ON events(row_num) WHERE exported = 0;
CREATE TABLE IF NOT EXISTS mission_venue_research (
    mission_id TEXT NOT NULL, robot_id TEXT NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY(mission_id, robot_id)
);
CREATE INDEX IF NOT EXISTS by_robot_mission ON events(json_extract(body, '$.robot_id'), mission_id);
"""


def _label(s: object) -> bool:
    return isinstance(s, str) and LABEL.fullmatch(s) is not None


def _number(n: object) -> bool:
    return type(n) in (int, float) and -1e20 <= n <= 1e20 and math.isfinite(n)


def _elapsed_ms(start, end):
    if not (start and end):
        return None
    diff = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    return round(diff.total_seconds() * 1000) if diff.total_seconds() >= 0 else None


def _mission_timeline(db, mission, robot, counts):
    # Keep the first two and final two occurrences of each stage. The underlying
    # ledger retains every event, including routine movement and camera samples.
    rows = db.execute(
        """WITH scoped AS (
                SELECT row_num, captured_at, body, json_extract(body,'$.kind') AS kind
                FROM events WHERE mission_id=? AND json_extract(body,'$.robot_id')=?
                  AND json_extract(body,'$.kind') IN (SELECT value FROM json_each(?))
            ), ranked AS (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY kind ORDER BY captured_at, row_num) AS sequence,
                       COUNT(*) OVER (PARTITION BY kind) AS occurrences FROM scoped
            )
            SELECT body FROM ranked WHERE sequence <= 2 OR sequence > occurrences - 2
            ORDER BY captured_at, row_num""",
        (mission, robot, json.dumps(TIMELINE_KINDS)),
    )
    events = []
    for (body,) in rows:
        row = json.loads(body)
        entry = {key: row[key] for key in ("kind", "source")}
        entry["captured_at"] = row["captured_at"].replace(" ", "T") + "Z"
        for key in ("x", "y", "frame_count", "width", "height", "duration_ms", "correlation_id"):
            if row.get(key) is not None:
                entry[key] = row[key]
        events.append(entry)
    total = sum(counts.get(kind, 0) for kind in TIMELINE_KINDS)
    return {"timezone": "UTC", "total_events": total, "omitted_events": total - len(events), "events": events}


def _operational_metrics(counts, first, last, coordinates):
    """Use the same definitions for a SQLite snapshot and one ClickHouse response."""

    def since_start(kind):
        return _elapsed_ms(first.get("mission_started"), first.get(kind))

    traces = {}
    for name, kind in (
        ("measured", "position_observed"),
        ("estimated", "position_estimated"),
        ("simulated", "simulated_position"),
    ):
        n = counts.get(kind, 0)
        xy, streams, span_x, span_y = coordinates.get(kind, (None, None, None, None))
        traces[name] = {
            "samples": n,
            "samples_with_xy": xy if n else 0,
            "coordinate_span_xy_m": (
                [round(float(span_x), 3), round(float(span_y), 3)]
                if xy is not None
                and xy >= 2
                and streams == 1
                and _number(span_x)
                and _number(span_y)
                else None
            ),
            "sample_window_ms": _elapsed_ms(first.get(kind), last.get(kind))
            if n >= 2
            else None,
        }
    return {
        "start_to_first_robot_verification_ms": since_start("robot_verified"),
        "start_to_first_medic_approved_handoff_ms": since_start("handoff_reviewed"),
        "control": {
            "joystick_commands": counts.get("drive_commanded", 0),
            "navigation_writes": counts.get("navigation_commanded", 0),
            "drive_rejections": counts.get("drive_rejected", 0),
            "drive_timeouts": counts.get("drive_timeout", 0),
            "navigation_write_failures": counts.get("navigation_write_failed", 0),
        },
        "position_traces": traces,
        "simulated_map": {
            "goals_accepted": counts.get("simulated_goal", 0),
            "goals_rejected": counts.get("simulated_goal_rejected", 0),
            "arrivals": counts.get("simulated_arrived", 0),
            "stops": counts.get("simulated_stopped", 0),
        },
        "mission_notes_saved": counts.get("mission_note_saved", 0),
    }


def _temporary_cloud_error(error):
    return isinstance(error, (TimeoutError, httpx.TimeoutException)) or (
        isinstance(error, httpx.HTTPStatusError)
        and error.response.status_code in (408, 429, 502, 503, 504)
    )


async def read_clickhouse_when_ready(client, url, *, params, content):
    """Allow an idle service to wake. Only SELECTs may use this bounded retry."""
    if not content.lstrip().upper().startswith(b"SELECT "):
        raise ValueError("The ClickHouse wakeup read must be a SELECT")
    async with asyncio.timeout(80):
        for attempt in range(2):
            try:
                response = await client.post(
                    url,
                    params={**params, "readonly": 1},
                    content=content,
                    timeout=httpx.Timeout(38, connect=6, write=5, pool=5),
                )
                response.raise_for_status()
                return response
            except (httpx.TimeoutException, httpx.HTTPStatusError) as error:
                if attempt or not _temporary_cloud_error(error):
                    raise
                await asyncio.sleep(1)


class FleetRecorder:
    def __init__(
        self,
        db: Path | str,
        *,
        clickhouse_url: str = "",
        user: str = "default",
        password: str = "",
        database: str = "default",
        record_position: bool = False,
        create_table: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.db = Path(db).expanduser()
        self._url = clickhouse_url
        self._database = database
        self._auth = (user, password)
        self._create_table = create_table
        self._transport = transport
        self._record_position = record_position
        self._queue = asyncio.Queue(maxsize=8192)
        self._wake = asyncio.Event()
        self._session = str(uuid4())
        self._seq = itertools.count(1)
        self._live = False
        self._writer = self._uploader = None
        self._http = None
        self._cloud_wakeup = None
        self._next_wakeup = 0
        self._initialized = False
        self._dropped = self._exported = 0
        self._storage_error = self._upload_error = None

    @classmethod
    def from_env(cls) -> FleetRecorder:
        state = Path(os.getenv("XDG_STATE_HOME") or (Path.home() / ".local/state"))
        return cls(
            os.getenv("MEDBOT_EVENTS_DB") or state / "medbot/fleet.sqlite3",
            clickhouse_url=os.getenv("CLICKHOUSE_URL", ""),
            user=os.getenv("CLICKHOUSE_USER", "default"),
            password=os.getenv("CLICKHOUSE_PASSWORD", ""),
            database=os.getenv("CLICKHOUSE_DATABASE", "default"),
            record_position=os.getenv("MEDBOT_RECORD_POSITION") == "1",
            create_table=os.getenv("CLICKHOUSE_CREATE_TABLE", "1") != "0",
        )

    @contextmanager
    def _open(self):
        conn = sqlite3.connect(self.db, timeout=3)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        self.db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(self.db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with self._open() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(LOCAL_SCHEMA)

    async def start(self):
        if self._live:
            return
        try:
            await asyncio.to_thread(self._init_db)
        except (OSError, sqlite3.Error):
            self._storage_error = "local storage unavailable"
            log.warning("Fleet telemetry storage unavailable")
            return
        self._storage_error = None
        self._initialized = True
        self._live = True
        self._writer = asyncio.create_task(self._write_loop())
        if self._url:
            self._http = httpx.AsyncClient(
                auth=self._auth,
                transport=self._transport,
                timeout=httpx.Timeout(40, connect=6, write=10, pool=5),
                follow_redirects=False,
                trust_env=False,
            )
            self._uploader = asyncio.create_task(self._upload_loop())

    def record(
        self,
        mission_id: str,
        robot_id: str,
        kind: str,
        *,
        source: str = "gateway",
        correlation_id: str | None = None,
        duration_ms: float | None = None,
        vx: float | None = None,
        vy: float | None = None,
        yaw: float | None = None,
        x: float | None = None,
        y: float | None = None,
        z: float | None = None,
        width: int | None = None,
        height: int | None = None,
        frame_count: int | None = None,
    ) -> bool:
        """Queue one observation on the FastAPI event loop. True means queued in RAM."""
        valid = (
            self._live
            and kind in KINDS
            and kind != "mission_note_saved"  # saved atomically with its private note
            and all(_label(s) for s in (mission_id, robot_id, source))
            and (correlation_id is None or _label(correlation_id))
            and (duration_ms is None or (_number(duration_ms) and duration_ms >= 0))
        )
        for v in (vx, vy, yaw):
            if v is not None and (
                kind
                not in {"drive_commanded", "navigation_commanded", "simulated_position"}
                or not _number(v)
                or (kind != "simulated_position" and abs(v) > 1)
            ):
                valid = False
        for pos in (x, y, z):
            if pos is not None and (
                kind
                not in {
                    "position_observed",
                    "position_estimated",
                    "simulated_position",
                    "simulated_goal",
                    "simulated_arrived",
                    "simulated_person_found",
                    "simulated_person_reported",
                }
                or not _number(pos)
            ):
                valid = False
        for metric in (width, height, frame_count):
            if metric is not None and (
                not kind.startswith("camera_")
                or type(metric) is not int
                or not 0 <= metric <= 2**32 - 1
            ):
                valid = False
        if not valid or self._queue.full():
            self._dropped += 1
            return False
        if (
            kind in {"position_observed", "position_estimated"}
            and not self._record_position
        ):
            x = y = z = None
        row = {
            "event_id": str(uuid4()),
            "mission_id": mission_id,
            "robot_id": robot_id,
            "source": source,
            "source_session": self._session,
            "source_seq": next(self._seq),
            "kind": kind,
            "captured_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            "correlation_id": correlation_id,
            "duration_ms": duration_ms,
            "vx": vx,
            "vy": vy,
            "yaw": yaw,
            "x": x,
            "y": y,
            "z": z,
            "width": width,
            "height": height,
            "frame_count": frame_count,
        }
        self._queue.put_nowait(row)
        return True

    def status(self):
        return {
            "recording": self._live,
            "clickhouse_configured": bool(self._url),
            "queued_in_memory": self._queue.qsize(),
            "dropped": self._dropped,
            "exported_this_process": self._exported,
            "storage_error": self._storage_error,
            "upload_error": self._upload_error,
        }

    def store_note_event(self, db, mission_id: str, robot_id: str, note_id: int):
        """Called in the transaction that persists the generated note. No note content leaves it."""
        if not (
            _label(mission_id)
            and _label(robot_id)
            and type(note_id) is int
            and note_id > 0
        ):
            raise ValueError("Invalid mission note telemetry identity")
        # Multiple calls or an interrupted note revision refer to the same logical event.
        event_id = uuid5(
            NAMESPACE_URL, f"medbot:mission-note/{mission_id}/{robot_id}/{note_id}"
        )
        row = {
            "event_id": str(event_id),
            "mission_id": mission_id,
            "robot_id": robot_id,
            "source": "gemini_note",
            "source_session": self._session,
            "source_seq": next(self._seq),
            "kind": "mission_note_saved",
            "captured_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
        }
        self._insert_rows(db, [row])

    def store_handoff_event(
        self, db, mission, robot, kind, revision, correlation, stamp
    ):
        """Persist the exportable milestone in the same transaction as its private record."""
        if kind not in {"handoff_reviewed", "handoff_acknowledged"} or not all(
            _label(value) for value in (mission, robot, revision, correlation)
        ):
            raise ValueError("Invalid handoff event")
        self._insert_rows(db, [{
            "event_id": str(uuid5(NAMESPACE_URL, f"medbot:{kind}/{mission}/{robot}/{revision}")),
            "mission_id": mission,
            "robot_id": robot,
            "source": "operator_readback" if kind == "handoff_acknowledged" else "operator_approval",
            "source_session": self._session,
            "source_seq": next(self._seq),
            "kind": kind,
            "correlation_id": correlation,
            "captured_at": stamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
        }])

    def wake_exporter(self):
        """Call on the gateway loop after a synchronous local note transaction commits."""
        self._wake.set()

    @staticmethod
    def _insert_rows(conn, rows):
        conn.executemany(
            "INSERT OR IGNORE INTO events(event_id, mission_id, captured_at, body)"
            " VALUES (?, ?, ?, ?)",
            [
                (
                    r["event_id"],
                    r["mission_id"],
                    r["captured_at"],
                    json.dumps(r, separators=(",", ":")),
                )
                for r in rows
            ],
        )

    def _store(self, rows):
        with self._open() as conn:
            self._insert_rows(conn, rows)

    async def _write_loop(self):
        while True:
            rows = [await self._queue.get()]
            while len(rows) < BATCH and not self._queue.empty():
                rows.append(self._queue.get_nowait())
            while True:
                try:
                    await asyncio.to_thread(self._store, rows)
                    break
                except sqlite3.Error:
                    self._storage_error = "local write failed"
                    await asyncio.sleep(0.5)
            self._storage_error = None
            for _ in rows:
                self._queue.task_done()
            self._wake.set()

    def _pending(self, through):
        with self._open() as conn:
            return conn.execute(
                "SELECT row_num, body FROM events WHERE exported = 0 AND row_num <= ? "
                "ORDER BY row_num LIMIT ?",
                (through, BATCH),
            ).fetchall()

    async def export_batch(self, client, *, through=2**63 - 1):
        """Send one original spool batch. None means another exporter owns it, zero means empty."""
        # Keep the queue writable while waiting on Cloud. A lock on the SQLite connection itself
        # would block the live recorder. Original event IDs also cover older gateways and lost acks.
        flag = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(
            os.open(str(self.db) + ".upload.lock", flag, 0o600), "wb"
        ) as guard:
            if fcntl:
                try:
                    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return None
            rows = await asyncio.to_thread(self._pending, through)
            if rows:
                data = ("\n".join(body for _, body in rows) + "\n").encode()
                await self._query(
                    f"INSERT INTO {TABLE} FORMAT JSONEachRow", data, client=client
                )
                await asyncio.to_thread(self._mark_sent, rows)
            return len(rows)

    def _mark_sent(self, rows):
        with self._open() as conn:
            conn.executemany(
                "UPDATE events SET exported = 1 WHERE row_num = ?",
                [(n,) for n, _ in rows],
            )

    def _wake_cold_service(self, error):
        if not _temporary_cloud_error(error) or not (
            urlsplit(self._url).hostname or ""
        ).endswith(".clickhouse.cloud"):
            return
        now = asyncio.get_running_loop().time()
        if now < self._next_wakeup or (
            self._cloud_wakeup and not self._cloud_wakeup.done()
        ):
            return
        self._next_wakeup = now + 90
        self._cloud_wakeup = asyncio.create_task(self._warm_archive())

    async def _warm_archive(self):
        # Fast dashboard reads already fell back to the local spool. Keep one read alive for the next refresh.
        try:
            await read_clickhouse_when_ready(
                self._http,
                self._url,
                params={"database": self._database},
                content=b"SELECT 1",
            )
        except (httpx.HTTPError, TimeoutError):
            pass

    async def _query(self, sql, data=b"", *, client=None):
        res = await (client or self._http).post(
            self._url,
            params={
                "database": self._database,
                "query": sql,
                "wait_end_of_query": 1,
                **({"async_insert": 1, "wait_for_async_insert": 1} if data else {}),
            },
            content=data,
        )
        res.raise_for_status()
        # Both CREATE and INSERT return HTTP 200 with no result rows. A proxy
        # page or a late ClickHouse exception in the body is not an insert ack.
        if (
            res.status_code != 200
            or res.content.strip()
            or res.headers.get("X-ClickHouse-Exception-Code", "0") != "0"
        ):
            raise httpx.RemoteProtocolError("Invalid ClickHouse acknowledgement")

    async def _upload_loop(self):
        table_ready = not self._create_table
        pause = 1
        while True:
            self._wake.clear()
            try:
                if not table_ready:
                    await self._query(SCHEMA)
                    table_ready = True
                count = await self.export_batch(self._http)
                if count is None:
                    await asyncio.sleep(0.5)
                    continue
                self._exported += count
                self._upload_error = None
                pause = 1
                if not count:
                    await self._wake.wait()
                elif count < BATCH:
                    await asyncio.sleep(
                        0.5
                    )  # batch small bursts without slowing the control path
            except (httpx.HTTPError, httpx.InvalidURL, sqlite3.Error, OSError) as exc:
                self._upload_error = (
                    f"ClickHouse HTTP {exc.response.status_code}"
                    if isinstance(exc, httpx.HTTPStatusError)
                    else type(exc).__name__
                )
                await asyncio.sleep(pause)
                pause = min(30, pause * 2)

    def _read(self, mission_id, limit):
        with self._open() as conn:
            # The start can have scrolled out of the latest page of telemetry.
            conn.execute("BEGIN")
            starts = dict(
                conn.execute(
                    "SELECT json_extract(body,'$.robot_id') AS robot, MIN(captured_at) FROM events "
                    "WHERE mission_id=? AND json_extract(body,'$.kind') = 'mission_started' GROUP BY robot",
                    (mission_id,),
                )
            )
            rows = conn.execute(
                "SELECT body FROM events WHERE mission_id = ? "
                "ORDER BY captured_at DESC, row_num DESC LIMIT ?",
                (mission_id, limit),
            ).fetchall()
        events = [json.loads(body) for (body,) in reversed(rows)]
        for event in events:
            event["mission_elapsed_ms"] = _elapsed_ms(
                starts.get(event["robot_id"]), event["captured_at"]
            )
        return events

    async def timeline(self, mission_id: str, limit: int = 100) -> list[dict]:
        """Last N local events for one mission, chronological, including offline observations."""
        if not _label(mission_id) or not self._initialized:
            return []
        if self._live:
            try:
                await asyncio.wait_for(self._queue.join(), 0.4)
            except TimeoutError:
                pass
        return await asyncio.to_thread(
            self._read, mission_id, min(1000, max(1, int(limit)))
        )

    def _milestones(self, mission_id, robot_id):
        # Select the latest event per kind, then reserve the limited evidence slots for
        # observed stages of the rescue before routine controls and connection events.
        with self._open() as conn:
            rows = conn.execute(
                """
                SELECT body FROM events WHERE row_num IN (
                    SELECT max(row_num) FROM events WHERE mission_id = ? AND json_extract(body,'$.robot_id') = ?
                    GROUP BY json_extract(body, '$.kind')
                ) ORDER BY captured_at DESC, row_num DESC
            """,
                (mission_id, robot_id),
            ).fetchall()
        latest = [json.loads(body) for (body,) in rows]
        latest.sort(key=lambda row: row["kind"] not in HANDOFF_KINDS)
        return sorted(latest[:11], key=lambda row: (row["captured_at"], row["source_seq"]))

    async def milestones(self, mission_id, robot_id):
        if not self._initialized:
            return []
        if self._live:
            try:
                await asyncio.wait_for(self._queue.join(), 0.4)
            except TimeoutError:
                pass
        return await asyncio.to_thread(self._milestones, mission_id, robot_id)

    async def save_venue_research(
        self, mission, robot, evidence, correlation=None, duration_ms=None
    ):
        """Persist a public lookup and its scoped return milestone in one local transaction."""
        if not self._initialized:
            raise OSError("Local venue research storage unavailable")
        event = None
        if correlation is not None:
            # The request milestones use the FIFO writer. Commit them before the
            # direct return transaction, including when both share a millisecond.
            await self.flush_mission_events()
            if (
                not all(_label(value) for value in (mission, robot, correlation))
                or not _number(duration_ms)
                or duration_ms < 0
            ):
                raise ValueError("Invalid lookup milestone")
            event = {
                "event_id": str(
                    uuid5(
                        NAMESPACE_URL,
                        f"medbot:reference-returned/{mission}/{robot}/{correlation}",
                    )
                ),
                "mission_id": mission,
                "robot_id": robot,
                "kind": "reference_returned",
                "source": "gateway",
                "source_session": self._session,
                "source_seq": next(self._seq),
                "captured_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                "correlation_id": correlation,
                "duration_ms": duration_ms,
            }

        def write():
            with self._open() as db:
                db.execute(
                    "INSERT INTO mission_venue_research VALUES(?,?,?) "
                    "ON CONFLICT(mission_id,robot_id) DO UPDATE SET evidence=excluded.evidence",
                    (mission, robot, json.dumps(evidence)),
                )
                if event:
                    self._insert_rows(db, [event])

        await asyncio.to_thread(write)
        if event:
            self.wake_exporter()

    @staticmethod
    def venue_research_at_finish(db, mission, robot):
        # Read from the same transaction which freezes the mission evidence.
        row = db.execute(
            "SELECT evidence FROM mission_venue_research WHERE mission_id=? AND robot_id=?",
            (mission, robot),
        ).fetchone()
        return json.loads(row[0]) if row else {"R0": {"status": "no_saved_lookup"}}

    @staticmethod
    def mission_event_evidence(conn, mission_id, robot_id):
        """Read from the caller's transaction so private records and events can share a cutoff."""
        rows = conn.execute(
            """WITH scoped AS (
                   SELECT json_extract(body,'$.kind') AS kind, captured_at, exported,
                       json_extract(body,'$.x') AS x, json_extract(body,'$.y') AS y,
                       json_extract(body,'$.source') || '/' || json_extract(body,'$.source_session') AS stream
                   FROM events WHERE mission_id=? AND json_extract(body,'$.robot_id')=?
               )
               SELECT kind, COUNT(*), MIN(captured_at), MAX(captured_at), SUM(exported),
                   COUNT(*) FILTER (WHERE x IS NOT NULL AND y IS NOT NULL),
                   COUNT(DISTINCT stream) FILTER (WHERE x IS NOT NULL AND y IS NOT NULL),
                   MAX(x) FILTER (WHERE y IS NOT NULL) - MIN(x) FILTER (WHERE y IS NOT NULL),
                   MAX(y) FILTER (WHERE x IS NOT NULL) - MIN(y) FILTER (WHERE x IS NOT NULL)
               FROM scoped GROUP BY kind ORDER BY kind""",
            (mission_id, robot_id),
        ).fetchall()
        counts = {kind: n for kind, n, *_ in rows}
        chronology = _mission_timeline(conn, mission_id, robot_id, counts)
        timings = correlated_timings(conn, mission_id, robot_id, chronology)
        first = {kind: begin for kind, _, begin, *_ in rows}
        last = {kind: end for kind, _, _, end, *_ in rows}
        coordinates = {r[0]: r[5:] for r in rows}
        return {
            "database": "local SQLite",
            "captured_times": "UTC",
            "counts": counts,
            "first_seen": first,
            "last_seen": last,
            "timeline": chronology,
            "correlated_timings": timings,
            "exported_rows": sum(r[4] for r in rows),
            "operational_metrics": _operational_metrics(
                counts, first, last, coordinates
            ),
        }

    def _drill_counts(self, mission_id, robot_id):
        with self._open() as conn:
            conn.execute("BEGIN")
            return self.mission_event_evidence(conn, mission_id, robot_id)

    async def flush_mission_events(self):
        if not self._initialized or not self._live:
            raise OSError("Mission storage unavailable")
        await asyncio.wait_for(self._queue.join(), timeout=3)

    async def drill_metrics(self, mission_id, robot_id):
        """A persisted event snapshot with an independent ClickHouse comparison."""
        await self.flush_mission_events()
        ledger = await asyncio.to_thread(self._drill_counts, mission_id, robot_id)
        return ledger, await self.compare_archive(mission_id, robot_id, ledger)

    async def compare_archive(self, mission_id, robot_id, ledger):
        """Compare only the supplied ledger horizon; never replace its event counts."""
        if not self._http:
            return {"database": "ClickHouse", "status": "not configured"}
        cutoff = max(ledger["last_seen"].values(), default=None)
        if cutoff is None:
            # Replaying an empty completed mission must retain its original horizon.
            stamp = datetime.fromisoformat(ledger["exercise_finished_at"]) if "exercise_finished_at" in ledger else datetime.now(UTC)
            cutoff = stamp.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        cloud_host = (urlsplit(self._url).hostname or "").endswith(".clickhouse.cloud")
        # The uploader already owns the write. Give it a short chance to acknowledge
        # the final handoff/note before the independent, time-scoped archive read.
        def acknowledged():
            with self._open() as conn:
                return conn.execute(
                    "SELECT COUNT(*) FROM events WHERE mission_id=? AND json_extract(body,'$.robot_id')=? "
                    "AND captured_at<=? AND exported=1", (mission_id, robot_id, cutoff),
                ).fetchone()[0]

        total = sum(ledger["counts"].values())
        self.wake_exporter()
        deadline = asyncio.get_running_loop().time() + 2
        while ledger["exported_rows"] < total and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.1)
            ledger["exported_rows"] = await asyncio.to_thread(acknowledged)
        try:
            res = await read_clickhouse_when_ready(
                self._http, self._url,
                params={
                    "database": self._database,
                    "param_mission": mission_id,
                    "param_robot": robot_id,
                    "param_cutoff": cutoff,
                    "max_execution_time": 1,
                    **({"select_sequential_consistency": 1} if cloud_host else {}),
                    "wait_end_of_query": 1,
                },
                content=(
                    "SELECT kind, count() AS n, min(captured_at) AS first_seen, max(captured_at) AS last_seen, "
                    "countIf(isNotNull(x) AND isNotNull(y)) AS n_xy, "
                    "uniqExactIf(tuple(source, source_session), isNotNull(x) AND isNotNull(y)) AS n_streams, "
                    "maxIf(x, isNotNull(y)) - minIf(x, isNotNull(y)) AS span_x, "
                    "maxIf(y, isNotNull(x)) - minIf(y, isNotNull(x)) AS span_y "
                    f"FROM {TABLE} FINAL WHERE "
                    "mission_id={mission:String} AND robot_id={robot:String} "
                    "AND captured_at <= toDateTime64({cutoff:String}, 3, 'UTC') GROUP BY kind "
                    "LIMIT 256 FORMAT JSON"
                ).encode(),
            )
            rows = res.json()["data"]
            if not isinstance(rows, list) or len(rows) > 256:
                raise ValueError()
            counts = {
                row["kind"]: int(row["n"]) for row in rows if _label(row["kind"])
            }
            return {
                "database": "ClickHouse",
                "status": "queried",
                "cutoff_utc": cutoff.replace(" ", "T") + "Z",
                "comparison_scope": "Counts by kind through the inclusive UTC millisecond cutoff. A late event with the same timestamp can change archive counts.",
                "counts": counts,
                "archived_event_count": sum(counts.values()),
                "distinct_event_kinds": len(counts),
                "counts_match_local": counts == ledger["counts"],
                "operational_metrics": _operational_metrics(
                    counts,
                    {r["kind"]: r.get("first_seen") for r in rows},
                    {r["kind"]: r.get("last_seen") for r in rows},
                    {
                        r["kind"]: (
                            int(r["n_xy"]),
                            int(r["n_streams"]),
                            r.get("span_x"),
                            r.get("span_y"),
                        )
                        for r in rows
                        if "n_xy" in r and "n_streams" in r
                    },
                ),
            }
        except (
            TimeoutError,
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
        ) as error:
            self._wake_cold_service(error)
            return {"database": "ClickHouse", "status": "query unavailable"}

    def _local_trials(self, robot_id, limit, archived_ids=()):
        # Also look up any archived candidates outside the local top N. A late remote
        # insert must not overwrite the gateway's complete record of its own mission.
        # The archived ids go in as one bound JSON parameter (json_each), so the query is one literal: no SQL
        # is built from strings (the CI semgrep check, sqlalchemy-execute-raw-query). None: no restriction.
        archived = json.dumps([str(m) for m in archived_ids]) if archived_ids else None
        with self._open() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                WITH selected AS (
                    SELECT mission_id, captured_at, json_extract(body, '$.kind') AS kind,
                           json_extract(body, '$.source_session') AS source_session
                    FROM events WHERE json_extract(body, '$.robot_id') = ?
                        AND (? IS NULL OR mission_id IN (SELECT value FROM json_each(?)))
                )
                SELECT mission_id, min(CASE WHEN kind = 'mission_started' THEN captured_at END) AS started_at,
                    min(CASE WHEN kind = 'drill_finished' THEN captured_at END) AS drill_finished_at,
                    max(captured_at) AS last_event_at, count(*) AS event_count,
                    sum(kind = 'simulated_goal') AS map_goals, sum(kind = 'simulated_arrived') AS map_arrivals,
                    sum(kind = 'simulated_stopped') AS map_stops, sum(kind = 'simulated_goal_rejected') AS map_rejections,
                    sum(kind = 'drive_commanded') AS joystick_requests,
                    sum(kind = 'stop_commanded') AS stops, sum(kind = 'camera_clip_saved') AS clips,
                    sum(kind = 'drive_rejected') AS rejections, sum(kind = 'drive_timeout') AS drive_timeouts,
                    sum(kind = 'driver_disconnected') AS disconnects, sum(kind = 'relay_stale') AS relay_gaps,
                    CASE WHEN max(kind = 'mission_ended') THEN 'ended'
                         WHEN max(kind = 'mission_started' AND source_session = ?) AND ? THEN 'active'
                         WHEN max(kind = 'mission_started') THEN 'interrupted'
                         ELSE 'unknown' END AS status
                FROM selected GROUP BY mission_id ORDER BY last_event_at DESC, mission_id LIMIT ?
            """,
                [robot_id, archived, archived, self._session, self._live, limit],
            ).fetchall()
        return [self._trial_row(row, robot_id, "local") for row in rows]

    @staticmethod
    def _trial_row(row, robot_id, source):
        result = {
            key: int(row[key])
            for key in (
                "event_count",
                "map_goals",
                "map_arrivals",
                "map_stops",
                "map_rejections",
                "joystick_requests",
                "stops",
                "clips",
                "rejections",
                "drive_timeouts",
                "disconnects",
                "relay_gaps",
            )
        }
        result.update(
            mission_id=row["mission_id"],
            robot_id=robot_id,
            source=source,
            status=row["status"],
        )
        for key in ("started_at", "drill_finished_at", "last_event_at"):
            result[key] = (
                datetime.fromisoformat(row[key])
                .replace(tzinfo=UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z")
                if row[key]
                else None
            )
        result["drill_elapsed_ms"] = _elapsed_ms(result["started_at"], result["drill_finished_at"])
        return result

    async def _cloud_trials(self, robot_id, limit):
        if not self._http:
            return [], "not configured"
        sql = f"""
            SELECT mission_id,
                if(countIf(kind = 'mission_started') > 0, minIf(captured_at, kind = 'mission_started'), NULL) AS started_at,
                if(countIf(kind = 'drill_finished') > 0, minIf(captured_at, kind = 'drill_finished'), NULL) AS drill_finished_at,
                max(captured_at) AS last_event_at, count() AS event_count,
                countIf(kind = 'simulated_goal') AS map_goals, countIf(kind = 'simulated_arrived') AS map_arrivals,
                countIf(kind = 'simulated_stopped') AS map_stops, countIf(kind = 'simulated_goal_rejected') AS map_rejections,
                countIf(kind = 'drive_commanded') AS joystick_requests,
                countIf(kind = 'stop_commanded') AS stops, countIf(kind = 'camera_clip_saved') AS clips,
                countIf(kind = 'drive_rejected') AS rejections, countIf(kind = 'drive_timeout') AS drive_timeouts,
                countIf(kind = 'driver_disconnected') AS disconnects, countIf(kind = 'relay_stale') AS relay_gaps,
                if(countIf(kind = 'mission_ended') > 0, 'ended', 'unknown') AS status
            FROM {TABLE} FINAL WHERE robot_id = {{robot:String}}
            GROUP BY mission_id ORDER BY last_event_at DESC, mission_id LIMIT {{limit:UInt32}} FORMAT JSON
        """
        try:
            async with asyncio.timeout(1.2):
                response = await self._http.post(
                    self._url,
                    params={
                        "database": self._database,
                        "param_robot": robot_id,
                        "param_limit": limit,
                        "wait_end_of_query": 1,
                    },
                    content=sql.encode(),
                )
                response.raise_for_status()
                archive = response.json()["data"]
                if not isinstance(archive, list):
                    raise TypeError("Invalid archive response")
                return [
                    self._trial_row(row, robot_id, "clickhouse")
                    for row in archive[:limit]
                    if _label(row["mission_id"])
                ], "queried"
        except (
            TimeoutError,
            httpx.HTTPError,
            httpx.InvalidURL,
            KeyError,
            TypeError,
            ValueError,
        ) as error:
            self._wake_cold_service(error)
            warming = self._cloud_wakeup and not self._cloud_wakeup.done()
            return [], "retrying" if warming else "query unavailable"

    async def trials(self, robot_id: str, limit: int = 10) -> list[dict]:
        rows, _ = await self.trial_history(robot_id, limit)
        return rows

    async def trial_history(self, robot_id: str, limit: int = 10) -> tuple[list[dict], str]:
        """Authoritative local missions plus additional archived missions from ClickHouse."""
        if not _label(robot_id) or not self._initialized:
            return [], "query unavailable"
        limit = max(1, min(50, int(limit)))
        if self._live:
            try:
                await asyncio.wait_for(self._queue.join(), 0.4)
            except TimeoutError:
                pass
        local, (archive, archive_status) = await asyncio.gather(
            asyncio.to_thread(self._local_trials, robot_id, limit),
            self._cloud_trials(robot_id, limit),
        )
        current = {r["mission_id"]: r for r in local}
        merged = {r["mission_id"]: r for r in archive}
        missing = tuple(merged.keys() - current.keys())
        if missing:
            local_matches = await asyncio.to_thread(
                self._local_trials, robot_id, limit, missing
            )
            current.update((row["mission_id"], row) for row in local_matches)
        merged.update(current)
        ordered = sorted(merged.values(), key=lambda row: row["mission_id"])
        ordered.sort(key=lambda row: row["last_event_at"], reverse=True)
        return ordered[:limit], archive_status

    async def stop(self):
        if not self._live:
            return
        self._live = False
        try:
            await asyncio.wait_for(self._queue.join(), 4)
        except TimeoutError:
            log.warning("Fleet recorder shut down before its memory queue was durable")
        for task in (self._writer, self._uploader):
            if task is not None:
                task.cancel()
        await asyncio.gather(
            *(t for t in (self._writer, self._uploader) if t), return_exceptions=True
        )
        if self._cloud_wakeup:
            self._cloud_wakeup.cancel()
            await asyncio.gather(self._cloud_wakeup, return_exceptions=True)
        if self._http:
            await self._http.aclose()
