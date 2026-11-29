import asyncio
import json

import httpx
import pytest

from medbot.fleet_events import FleetRecorder


async def test_offline_timeline_is_durable_scoped_and_has_typed_evidence(tmp_path):
    db = tmp_path / "local.sqlite3"
    recorder = FleetRecorder(db)
    await recorder.start()
    try:
        assert recorder.record(
            "drill-A", "cerber", "drive_commanded", vx=0.4, vy=0, yaw=0
        )
        assert recorder.record(
            "drill-A", "cerber", "position_observed", x=19.32, y=49.9
        )
        assert recorder.record("drill-A", "cerber", "simulated_position", x=3, y=0)
        assert recorder.record(
            "drill-B", "cerber", "camera_ready", width=1280, height=720
        )
        assert not recorder.record("drill-A", "cerber", "drive_commanded", x=19.32)
        assert not recorder.record(
            "drill-A", "cerber", "drive_commanded", vx=float("nan")
        )
        assert not recorder.record("drill-A", "cerber", "camera_ready", width=-1)
    finally:
        await recorder.stop()

    reopened = FleetRecorder(db)
    await reopened.start()
    try:
        history = await reopened.timeline("drill-A")
        assert [r["kind"] for r in history] == [
            "drive_commanded",
            "position_observed",
            "simulated_position",
        ]
        assert history[0]["vx"] == 0.4
        assert history[1]["x"] is None and history[1]["y"] is None
        assert history[2]["x"] == 3
        assert await reopened.timeline("unknown") == []
        old_trial = (await reopened.trials("cerber"))[0]
        assert all(
            old_trial[key] == 0
            for key in ("map_goals", "map_arrivals", "map_stops", "map_rejections")
        )
    finally:
        await reopened.stop()


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (None, "ReadTimeout"),
        (httpx.Response(200, text="Code: 241. DB::Exception"), "RemoteProtocolError"),
        (httpx.Response(202), "RemoteProtocolError"),
        (
            httpx.Response(200, headers={"X-ClickHouse-Exception-Code": "241"}),
            "RemoteProtocolError",
        ),
    ],
)
async def test_ambiguous_delivery_replays_same_ids_after_restart(
    tmp_path, reply, error
):
    db = tmp_path / "local.sqlite3"
    sent = []
    seen = asyncio.Event()

    async def handle(request):
        query = request.url.params["query"]
        if query.lstrip().startswith("CREATE TABLE"):
            return httpx.Response(200)
        assert request.url.params["wait_for_async_insert"] == "1"
        sent.append([json.loads(s) for s in request.content.splitlines()])
        seen.set()
        if len(sent) == 1:
            if reply is not None:
                return reply
            raise httpx.ReadTimeout("ack lost", request=request)
        return httpx.Response(200)

    def instance():
        return FleetRecorder(
            db,
            clickhouse_url="https://clickhouse.example",
            transport=httpx.MockTransport(handle),
            record_position=True,
        )

    recorder = instance()
    await recorder.start()
    try:
        assert recorder.record("m01", "cerber", "position_observed", x=1.5, y=0.2)
        await asyncio.wait_for(seen.wait(), 3)
        assert recorder.status()["upload_error"] == error
        assert recorder.status()["exported_this_process"] == 0
    finally:
        await recorder.stop()

    replay = instance()
    await replay.start()
    try:
        async with asyncio.timeout(3):
            while not replay.status()["exported_this_process"]:
                await asyncio.sleep(0.01)
        assert sent[0] == sent[1]
        assert sent[1][0]["x"] == 1.5
        assert len(await replay.timeline("m01")) == 1
    finally:
        await replay.stop()


async def test_trials_merge_archive_by_mission_without_double_counting(tmp_path):
    def row(mission, count):
        return {
            "mission_id": mission,
            "started_at": "2025-01-01 12:00:00.000",
            "last_event_at": "2025-01-01 12:01:00.000",
            "event_count": str(count),
            "status": "ended",
            "map_goals": "5",
            "map_arrivals": "3",
            "map_stops": "2",
            "map_rejections": "1",
            **dict.fromkeys(
                (
                    "joystick_requests",
                    "stops",
                    "clips",
                    "rejections",
                    "drive_timeouts",
                    "disconnects",
                    "relay_gaps",
                ),
                "0",
            ),
        }

    ok = True

    async def handle(req):
        if "param_robot" in req.url.params:
            assert req.url.params["param_robot"] == "cerber"
            query = req.content.decode()
            assert (
                "FROM medbot_fleet_events FINAL WHERE robot_id = {robot:String}"
                in query
            )
            for kind, field in (
                ("simulated_goal", "map_goals"),
                ("simulated_arrived", "map_arrivals"),
                ("simulated_stopped", "map_stops"),
                ("simulated_goal_rejected", "map_rejections"),
            ):
                assert f"countIf(kind = '{kind}') AS {field}" in query
            return (
                httpx.Response(200, json={"data": [row("old", 18), row("new", 200)]})
                if ok
                else httpx.Response(503)
            )
        return httpx.Response(200)

    rec = FleetRecorder(
        tmp_path / "history",
        clickhouse_url="https://example.invalid",
        transport=httpx.MockTransport(handle),
    )
    await rec.start()
    try:
        for kind in (
            "mission_started",
            "drive_commanded",
            "drive_rejected",
            "stop_commanded",
            "simulated_goal",
            "simulated_goal",
            "simulated_goal",
            "simulated_arrived",
            "simulated_arrived",
            "simulated_stopped",
            "simulated_goal_rejected",
            "simulated_position",
        ):
            rec.record("new", "cerber", kind)
        rec.record("elsewhere", "another", "mission_started")
        trials = await rec.trials("cerber")
        assert [(t["mission_id"], t["source"]) for t in trials] == [
            ("new", "local"),
            ("old", "clickhouse"),
        ]
        current = trials[0]
        assert current["status"] == "active" and current["event_count"] == 12
        assert (
            current["joystick_requests"],
            current["rejections"],
            current["stops"],
        ) == (1, 1, 1)
        map_fields = ("map_goals", "map_arrivals", "map_stops", "map_rejections")
        assert tuple(current[key] for key in map_fields) == (3, 2, 1, 1)
        assert tuple(trials[1][key] for key in map_fields) == (5, 3, 2, 1)
        assert trials[1]["started_at"] == "2025-01-01T12:00:00.000Z"
        ok = False
        rec.record("new", "cerber", "mission_ended")
        history = await rec.trials("cerber")
        assert len(history) == 1 and history[0]["status"] == "ended"
    finally:
        await rec.stop()


async def test_note_event_is_atomic_private_and_retried_once_logically(tmp_path):
    accepted = []
    delivered = asyncio.Event()

    def serve(req):
        if req.url.params.get("query", "").startswith("INSERT"):
            accepted.extend(json.loads(line) for line in req.content.splitlines())
            delivered.set()
        return httpx.Response(200)

    rec = FleetRecorder(
        tmp_path / "notes.sqlite",
        clickhouse_url="https://fake.invalid",
        transport=httpx.MockTransport(serve),
    )
    await rec.start()
    try:
        with pytest.raises(RuntimeError, match="rolled back"), rec._open() as db:
            rec.store_note_event(db, "mission-1", "cerber", 1)
            raise RuntimeError("rolled back")
        assert await rec.timeline("mission-1") == []
        with rec._open() as db:
            for _ in range(2):
                rec.store_note_event(db, "mission-1", "cerber", 1)
        rec.wake_exporter()
        await asyncio.wait_for(delivered.wait(), 3)
        assert len(accepted) == 1
        assert accepted[0]["kind"] == "mission_note_saved"
        assert accepted[0]["source"] == "gemini_note"
        assert set(accepted[0]) == {
            "kind",
            "source",
            "event_id",
            "captured_at",
            "source_session",
            "source_seq",
            "mission_id",
            "robot_id",
        }
        with pytest.raises(ValueError, match="identity"), rec._open() as db:
            rec.store_note_event(db, "mission-1", "cerber", "a patient note")
        assert not rec.record(
            "mission-1",
            "cerber",
            "mission_note_saved",
            correlation_id="entered-by-hand",
        )
    finally:
        await rec.stop()


async def test_scoped_operational_metrics_distinguish_pose_sources_and_missing_handoff(
    tmp_path,
):
    reply = []

    def clickhouse(request):
        if request.content.startswith(b"SELECT"):
            assert (
                request.url.params["param_mission"] == "m1"
                and request.url.params["param_robot"] == "r1"
            )
            assert b"FINAL" in request.content and b"GROUP BY kind" in request.content
            assert b"uniqExactIf(tuple(source, source_session)" in request.content
            assert (
                b"LIMIT 256" in request.content
                and request.url.params["max_execution_time"] == "1"
            )
            return httpx.Response(200, json={"data": reply})
        return httpx.Response(200)

    rec = FleetRecorder(
        tmp_path / "measures",
        clickhouse_url="https://fake.invalid",
        transport=httpx.MockTransport(clickhouse),
    )
    await rec.start()
    try:
        for t, kind, fields in (
            (0, "mission_started", {}),
            (2, "robot_verified", {}),
            (2, "drive_commanded", {}),
            (4, "drive_rejected", {}),
            (10, "position_observed", {}),
            (12, "position_observed", {}),
            (14, "position_estimated", {"source": "a", "x": 1, "y": 2}),
            (15, "position_estimated", {"source": "b", "x": -4, "y": 9}),
            (17, "simulated_goal", {}),
            (17, "simulated_position", {"x": 2, "y": 3}),
            (19, "simulated_position", {"x": -1, "y": 4}),
            (20, "simulated_arrived", {}),
            (21, "handoff_ready", {}),
        ):
            # Deterministic clock on the records; use one session for this fixture.
            row = {
                "event_id": f"id-{kind}-{t}",
                "mission_id": "m1",
                "robot_id": "r1",
                "captured_at": f"2026-11-28 11:00:{t:02d}.000",
                "source": "fixture",
                "source_session": "session",
                "kind": kind,
            }
            rec._store([{**row, **fields}])
        rec.record("m1", "another", "handoff_reviewed")
        rec.record("another", "r1", "handoff_reviewed")
        # The remote archive can observe a subset of the local spool.
        reply.append(
            {
                "kind": "simulated_position",
                "n": "2",
                "n_xy": "2",
                "n_streams": "1",
                "span_x": 3.0,
                "span_y": 1.0,
                "first_seen": "2026-11-28 11:00:17.000",
                "last_seen": "2026-11-28 11:00:19.000",
            }
        )
        local, cloud = await rec.drill_metrics("m1", "r1")
        m = local["operational_metrics"]
        assert m["start_to_first_robot_verification_ms"] == 2000
        assert m["start_to_first_medic_approved_handoff_ms"] is None
        assert (
            m["control"]["drive_rejections"] == m["control"]["joystick_commands"] == 1
        )
        assert (
            m["simulated_map"]["goals_accepted"] == m["simulated_map"]["arrivals"] == 1
        )
        measured, estimated, simulated = (
            m["position_traces"][k] for k in ("measured", "estimated", "simulated")
        )
        assert measured == {
            "samples": 2,
            "samples_with_xy": 0,
            "coordinate_span_xy_m": None,
            "sample_window_ms": 2000,
        }
        assert (
            estimated["coordinate_span_xy_m"] is None
            and estimated["samples_with_xy"] == 2
        )
        assert simulated == {
            "samples": 2,
            "samples_with_xy": 2,
            "coordinate_span_xy_m": [3.0, 1.0],
            "sample_window_ms": 2000,
        }
        assert cloud["operational_metrics"]["position_traces"]["simulated"] == simulated
        assert (
            cloud["operational_metrics"]["start_to_first_robot_verification_ms"] is None
        )
        rec._store(
            [
                {
                    **row,
                    "event_id": "approved",
                    "kind": "handoff_reviewed",
                    "captured_at": "2026-11-28 11:00:24.005",
                }
            ]
        )
        local, _ = await rec.drill_metrics("m1", "r1")
        assert (
            local["operational_metrics"]["start_to_first_medic_approved_handoff_ms"]
            == 24005
        )
    finally:
        await rec.stop()


async def test_archive_stays_responsive_and_one_read_wakes_an_idle_cloud(tmp_path):
    started, release = asyncio.Event(), asyncio.Event()
    wakeups = 0

    async def cloud(request):
        nonlocal wakeups
        if request.content == b"SELECT 1":
            assert request.url.params["readonly"] == "1"
            wakeups += 1
            started.set()
            await release.wait()
            return httpx.Response(200, text="1")
        assert request.content.lstrip().startswith(b"SELECT")
        return httpx.Response(503)

    archive = FleetRecorder(tmp_path / "spool", clickhouse_url="https://example.clickhouse.cloud:8443",
                            create_table=False, transport=httpx.MockTransport(cloud))
    await archive.start()
    try:
        rows, status = await archive.trial_history("cerber")
        assert rows == [] and status == "retrying"
        await asyncio.wait_for(started.wait(), timeout=1)
        await archive.trials("cerber")
        assert wakeups == 1
    finally:
        release.set()
        await archive.stop()


async def test_cold_read_retries_a_timeout_and_rejects_writes():
    from medbot.fleet_events import read_clickhouse_when_ready

    calls = []
    async def cloud(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("cold service")
        return httpx.Response(200, text="1")

    async with httpx.AsyncClient(transport=httpx.MockTransport(cloud)) as client:
        url = "https://example.clickhouse.cloud"
        response = await read_clickhouse_when_ready(client, url, params={}, content=b"SELECT 1")
        assert response.text == "1" and len(calls) == 2
        assert all(req.url.params["readonly"] == "1" for req in calls)
        with pytest.raises(ValueError):
            await read_clickhouse_when_ready(client, url, params={}, content=b"INSERT INTO t VALUES (1)")
        assert len(calls) == 2


async def test_timed_review_and_handoff_keep_scope_and_find_amid_repeated_navigation(tmp_path):
    rec = FleetRecorder(tmp_path / "ledger")
    await rec.start()
    try:
        assert rec.record("m", "cerber", "simulated_search_started", source="map_simulator")
        assert rec.record("m", "cerber", "simulated_person_found", source="map_simulator", x=1, y=2)
        for x in range(9):
            assert rec.record("m", "cerber", "simulated_goal", source="map_simulator", x=x, y=0)
        for kind in ("driver_connected", "tracking_waiting", "camera_idle", "camera_ready",
                     "medic_joined", "robot_selected", "driver_disconnected", "stop_commanded"):
            assert rec.record("m", "cerber", kind)
        assert rec.record("m", "cerber", "camera_clip_saved", correlation_id="staged-clip", duration_ms=1250)
        assert rec.record("m", "another", "handoff_ready")

        local, _ = await rec.drill_metrics("m", "cerber")
        timeline = local["timeline"]
        entries = timeline["events"]
        assert timeline["timezone"] == "UTC" and timeline["omitted_events"] == 5
        assert timeline["total_events"] == len(entries) + 5
        assert [e["x"] for e in entries if e["kind"] == "simulated_goal"] == [0, 1, 7, 8]
        assert entries[-1]["kind"] == "camera_clip_saved" and entries[-1]["correlation_id"] == "staged-clip"
        assert entries[-1]["duration_ms"] == 1250
        assert all(e["captured_at"].endswith("Z") for e in entries)
        assert [e["captured_at"] for e in entries] == sorted(e["captured_at"] for e in entries)
        assert "handoff_ready" not in {e["kind"] for e in entries}

        handoff = await rec.milestones("m", "cerber")
        assert len(handoff) == 11 and all(e["robot_id"] == "cerber" for e in handoff)
        assert {"simulated_person_found", "camera_clip_saved"} <= {e["kind"] for e in handoff}
    finally:
        await rec.stop()
