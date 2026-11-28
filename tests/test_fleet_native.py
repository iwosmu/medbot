import asyncio
import json
from types import SimpleNamespace

import pytest

from medbot.drive import Driver
from medbot.fleet_events import FleetRecorder
from medbot.fleet_native import NativeTelemetry
from medbot.incidents.store import Store
from medbot.nav.odom import RobotOdom
from medbot.nav.phone import encode
from medbot.phonepose import Tracker


@pytest.mark.parametrize("record_coords", [True, False])
async def test_native_estimates_keep_source_freshness_and_privacy(
    tmp_path, record_coords
):
    now = [10.0]

    def clock():
        return now[0]

    odom = RobotOdom(clock=clock)
    phone = SimpleNamespace(clock=clock, tracker=Tracker())
    store = Store(tmp_path / "incidents")
    recorder = FleetRecorder(tmp_path / "events.db", record_position=record_coords)
    await recorder.start()
    bridge = NativeTelemetry(
        lambda kind, **fields: recorder.record("drill", "cerber", kind, **fields),
        phone=phone,
        odom=odom,
        store=store,
    )
    try:
        bridge._sample(clock())
        odom.feed(json.dumps({"n": 2, "x": 0, "y": 0, "z": 0.3, "yaw": 0}), clock())
        session = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"

        def phone_feed(seq, track="normal"):
            phone.tracker.feed(
                encode(seq, session, clock(), (1, 2, 3), (0, 0, 0, 1), track),
                clock(),
                "private-device-address",
            )

        phone_feed(1)
        bridge._sample(clock())
        odom.set_alignment(3, 4, 0, clock())
        phone.tracker.set_alignment(5, 6, 0, phone.tracker.session, clock())
        bridge._sample(clock())
        assert bridge.snapshot(include_pose=False)["robot_odometry"]["pose"] is None
        assert bridge.snapshot(include_pose=True)["phone_arkit"]["pose"]["x"] == 5
        now[0] += 0.1
        phone_feed(2)
        bridge._sample(clock())  # within the 1 Hz limit
        now[0] += 2
        bridge._sample(clock())
        assert bridge.snapshot(include_pose=True)["phone_arkit"]["pose"] is None
        phone_feed(3, "limited:excessive_motion")
        bridge._sample(clock())
        assert bridge.snapshot(include_pose=True)["phone_arkit"]["state"] == "limited"
        history = await recorder.timeline("drill")
        estimates = [r for r in history if r["kind"] == "position_estimated"]
        assert [(r["source"], r["x"], r["y"]) for r in estimates] == [
            (
                "robot_odometry",
                3 if record_coords else None,
                4 if record_coords else None,
            ),
            ("phone_arkit", 5 if record_coords else None, 6 if record_coords else None),
        ]
        assert {r["kind"] for r in history} == {
            "position_estimated",
            "tracking_waiting",
            "tracking_unplaced",
            "tracking_available",
            "tracking_stale",
            "tracking_limited",
        }
        assert "private-device-address" not in json.dumps(history)
    finally:
        await recorder.stop()


async def test_incidents_only_export_successful_new_mutations_and_opaque_ids(tmp_path):
    store = Store(tmp_path)
    prior = store.create("casualty", 2, 1)
    received = []
    bridge = NativeTelemetry(
        lambda kind, **fields: received.append((kind, fields)),
        phone=None,
        odom=None,
        store=store,
    )
    bridge.start()
    tag = store.create("casualty", 123, 456, name="Private name", note="private note")
    for seq in range(138):
        store.append_event("twin.step", {"source": "sim", "x": seq})
    store.update(tag["id"], {"note": "new private note"})
    store.delete(tag["id"])
    await bridge.close()  # flushes multiple batches
    assert received == [
        (event, {"source": "incident_store", "correlation_id": tag["id"]})
        for event in ("incident_created", "incident_updated", "incident_deleted")
    ]
    assert prior["id"] != tag["id"]


async def test_a_failing_telemetry_observer_cannot_prevent_a_deadman_stop():
    class Link:
        relay = False
        stops = 0

        def send(self, *sticks):
            return True

        def stop(self):
            self.stops += 1
            return True

        def close(self):
            pass

    link = Link()
    driver = Driver(link, deadman_s=0.02, tick_s=0.005)
    events = []

    def faulty(kind, **metrics):
        events.append((kind, metrics))
        raise RuntimeError("test observer")

    driver.on_auto_event = faulty
    driver.on_deadman = lambda: faulty("timeout")
    driver.start()
    try:
        token = driver.engage(lambda why: None)
        assert driver.auto_command(token, 2, -0.3, 0)
        async with asyncio.timeout(1):
            while not link.stops:
                await asyncio.sleep(0.01)
        assert not driver.moving and not driver.auto
        assert not driver.auto_command(token, 1, 0, 0)
        assert [kind for kind, fields in events] == [
            "navigation_engaged",
            "navigation_commanded",
            "navigation_cancelled",
            "timeout",
        ]
        assert events[1][1] == {"vx": 1.0, "vy": -0.3, "yaw": 0.0}
        assert not driver._task.done()
    finally:
        await driver.close()


def test_native_operator_api_feeds_the_scoped_fleet_review(tmp_path, enrolled_medic):
    from fastapi.testclient import TestClient

    from medbot.app import create_app
    from medbot.fleet_sites import SimulatedLink

    odom = RobotOdom(clock=lambda: 10.0)
    odom.feed('{"n":1,"x":0,"y":0,"z":0.3,"yaw":0}', 10.0)
    odom.set_alignment(8, 9, 0, 10.0)
    rec = FleetRecorder(tmp_path / "fleet.db")
    app = create_app(
        SimulatedLink(),
        "",
        8000,
        spawn_video=False,
        data_dir=tmp_path / "station",
        robot=odom,
        auth=enrolled_medic.auth,
        recorder=rec,
    )
    url = "/api/fleet/cerber/overview"
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get(url).status_code == 401
        enrolled_medic.login(client)
        entry = client.get(url).json()["native_tracking"]["robot_odometry"]
        assert entry == {"state": "tracking", "age_s": 0, "pose": None}
        enrolled_medic.connect(client, "cerber")
        entry = client.get(url).json()["native_tracking"]["robot_odometry"]
        assert entry["pose"] == {"x": 8, "y": 9, "heading": 0}
        added = client.post(
            "/api/incidents",
            json={"type": "casualty", "x": 8, "y": 9, "note": "private drill case"},
        )
        assert added.status_code == 201

    async def read_session():
        await rec.start()
        try:
            return await rec.timeline(app.state.fleet.missions["cerber"])
        finally:
            await rec.stop()

    # Reopen with a new recorder bound to this event loop.
    rec = FleetRecorder(tmp_path / "fleet.db")
    events = asyncio.run(read_session())
    assert [
        (r["source"], r["correlation_id"])
        for r in events
        if r["kind"] == "incident_created"
    ] == [("incident_store", added.json()["id"])]
    assert all(r["x"] is None for r in events)
    assert "private drill case" not in json.dumps(events)
