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
