import asyncio
import json

import httpx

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
    finally:
        await reopened.stop()


async def test_ambiguous_delivery_replays_same_ids_after_restart(tmp_path):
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
        assert recorder.status()["upload_error"] == "ReadTimeout"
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
            assert (
                "FROM medbot_fleet_events FINAL WHERE robot_id = {robot:String}"
                in req.content.decode()
            )
            return (
                httpx.Response(200, json={"data": [row("old", 4), row("new", 200)]})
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
        ):
            rec.record("new", "cerber", kind)
        rec.record("elsewhere", "another", "mission_started")
        trials = await rec.trials("cerber")
        assert [(t["mission_id"], t["source"]) for t in trials] == [
            ("new", "local"),
            ("old", "clickhouse"),
        ]
        current = trials[0]
        assert current["status"] == "active" and current["event_count"] == 4
        assert (
            current["joystick_requests"],
            current["rejections"],
            current["stops"],
        ) == (1, 1, 1)
        assert trials[1]["started_at"] == "2025-01-01T12:00:00.000Z"
        ok = False
        rec.record("new", "cerber", "mission_ended")
        history = await rec.trials("cerber")
        assert len(history) == 1 and history[0]["status"] == "ended"
    finally:
        await rec.stop()
