"""The real preview exporter is exercised by the public ClickHouse setup command."""

import json
import runpy
from pathlib import Path

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_fleet_clickhouse.py"


@pytest.mark.parametrize("matched", [True, False])
async def test_verifier_requires_remote_readback_of_inserted_uuid(matched, tmp_path):
    probe = runpy.run_path(SCRIPT)
    captured = []

    def serve(req):
        if req.url.params.get("query", "").startswith("INSERT INTO"):
            assert (
                req.url.params["async_insert"]
                == req.url.params["wait_for_async_insert"]
                == "1"
            )
            captured.append(json.loads(req.content))
        elif req.content.startswith(b"SELECT"):
            assert len(captured) == 1
            row = captured[0]
            assert row["source"] == "setup_check" and row["robot_id"] == "setup-check"
            assert (
                req.url.params["param_mission"] == row["mission_id"]
                and req.url.params["param_event"] == row["event_id"]
            )
            return httpx.Response(
                200, json={"data": [{"id": row["event_id"]}] if matched else []}
            )
        return httpx.Response(200)

    config = {k: "" for k in probe["KEYS"]}
    config.update(
        CLICKHOUSE_URL="https://private.invalid",
        CLICKHOUSE_PASSWORD="fake-private-setting",
    )
    check = probe["verify"](
        config, transport=httpx.MockTransport(serve), startup_seconds=3
    )
    if matched:
        event = await check
        assert captured[0]["event_id"] == event
    else:
        with pytest.raises(ValueError, match="exact synthetic event"):
            await check
    # A successful setup can save a password with spaces or punctuation. Keep the other provider intact.
    private = tmp_path / ".env"
    private.write_text(
        "# Demo\nGEMINI_API_KEY='other-test-setting'\nCLICKHOUSE_PASSWORD=old\n"
    )
    config["CLICKHOUSE_PASSWORD"] = " sample' $pass\\word "
    probe["save_settings"](private, config)
    assert private.stat().st_mode & 0o777 == 0o600
    assert "other-test-setting" in private.read_text()
    assert probe["read_settings"](private, environ={}) == config


def test_private_http_credentials_require_loopback_or_tls():
    checked = runpy.run_path(SCRIPT)["checked_url"]
    assert checked("http://127.0.0.1:8123/").endswith(":8123")
    for s in (
        "http://remote.example",
        "https://user:secret@remote.example",
        "https://host/?password=secret",
    ):
        with pytest.raises(ValueError):
            checked(s)


async def test_sync_verifies_original_events_and_leaves_new_arrivals_for_next_run(
    tmp_path,
):
    import sqlite3

    from medbot.fleet_events import FleetRecorder

    program = runpy.run_path(SCRIPT)
    db = tmp_path / "preview.sqlite3"
    ledger = FleetRecorder(db)
    await ledger.start()
    try:
        assert ledger.record("old-mission", "cerber", "mission_started")
        await ledger._queue.join()
        with sqlite3.connect(db) as conn:
            original = conn.execute("SELECT event_id FROM events").fetchone()[0]
        saved = {}
        requests = []

        async def remote(request):
            requests.append(request)
            if request.url.params.get("query", "").startswith("INSERT"):
                rows = [json.loads(line) for line in request.content.splitlines()]
                saved.update({row["event_id"]: row["mission_id"] for row in rows})
                if len(requests) == 1:
                    assert ledger.record("new-mission", "cerber", "mission_ended")
                    await ledger._queue.join()
                return httpx.Response(200)
            assert (
                request.content.startswith(b"SELECT ")
                and request.url.params["readonly"] == "1"
            )
            event = request.url.params["param_event"]
            assert saved[event] == request.url.params["param_mission"]
            return httpx.Response(200, json={"data": [{"id": event}]})

        conf = {
            "CLICKHOUSE_URL": "https://standin.clickhouse.cloud",
            "CLICKHOUSE_DATABASE": "medbot",
            "CLICKHOUSE_USER": "fleet",
            "CLICKHOUSE_PASSWORD": "temporary",
        }
        run = lambda: program["sync_missions"](
            conf, db, transport=httpx.MockTransport(remote)
        )
        assert await run()
        with sqlite3.connect(db) as conn:
            assert conn.execute(
                "SELECT event_id FROM events WHERE exported=1"
            ).fetchall() == [(original,)]
            assert (
                conn.execute("SELECT count(*) FROM events WHERE exported=0").fetchone()[
                    0
                ]
                == 1
            )
        assert await run() and len(saved) == 2
        requests.clear()
        assert (
            await run()
            and len(requests) == 1
            and requests[0].content.startswith(b"SELECT ")
        )
    finally:
        await ledger.stop()


async def test_sync_ambiguous_insert_reuses_event_id_and_reports_readback_failure(
    tmp_path, capsys
):
    from medbot.fleet_events import FleetRecorder

    program = runpy.run_path(SCRIPT)
    config = {
        "CLICKHOUSE_URL": "https://standin.clickhouse.cloud",
        "CLICKHOUSE_DATABASE": "medbot",
        "CLICKHOUSE_USER": "fleet",
        "CLICKHOUSE_PASSWORD": "secret-check",
    }
    db = tmp_path / "preview.sqlite3"
    assert await program["sync_missions"](config, db)
    ledger = FleetRecorder(db)
    await ledger.start()
    try:
        assert ledger.record("demo", "cerber", "mission_started")
    finally:
        await ledger.stop()
    writes = []

    def serve(req):
        if req.url.params.get("query", "").startswith("INSERT"):
            writes.append(json.loads(req.content)["event_id"])
            if len(writes) == 1:
                raise httpx.ReadTimeout("ambiguous ack")
            return httpx.Response(200)
        return httpx.Response(200, json={"data": []})

    assert not await program["sync_missions"](
        config, db, transport=httpx.MockTransport(serve)
    )
    assert len(writes) == 2 and writes[0] == writes[1]
    output = capsys.readouterr().out
    assert (
        "Remaining local backlog: 0." in output
        and "FAILED" in output
        and "secret-check" not in output
    )
    with pytest.raises(ValueError, match="UNCONFIGURED"):
        await program["sync_missions"](dict(config, CLICKHOUSE_URL=""), db)


async def test_live_exporter_and_explicit_sync_share_the_batch_lock(
    tmp_path, monkeypatch
):
    import asyncio

    from medbot.fleet_events import FleetRecorder

    program = runpy.run_path(SCRIPT)
    db = tmp_path / "preview.sqlite3"
    started, busy, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    ids = []

    async def cloud(req):
        if req.url.params.get("query", "").startswith("INSERT"):
            ids.append(json.loads(req.content)["event_id"])
            started.set()
            await release.wait()
            return httpx.Response(200)
        assert req.url.params["param_event"] == ids[0]
        return httpx.Response(200, json={"data": [{"id": ids[0]}]})

    transport = httpx.MockTransport(cloud)
    config = {
        "CLICKHOUSE_URL": "https://standin.clickhouse.cloud",
        "CLICKHOUSE_DATABASE": "medbot",
        "CLICKHOUSE_USER": "fleet",
        "CLICKHOUSE_PASSWORD": "temporary",
    }
    live = FleetRecorder(
        db,
        clickhouse_url=config["CLICKHOUSE_URL"],
        create_table=False,
        transport=transport,
    )
    original = FleetRecorder.export_batch

    async def observe(recorder, *args, **kwargs):
        count = await original(recorder, *args, **kwargs)
        if recorder is not live and count is None:
            busy.set()
        return count

    monkeypatch.setattr(FleetRecorder, "export_batch", observe)
    await live.start()
    try:
        assert live.record("drill", "cerber", "mission_started")
        await asyncio.wait_for(started.wait(), 2)
        sync = asyncio.create_task(
            program["sync_missions"](config, db, transport=transport)
        )
        await asyncio.wait_for(busy.wait(), 2)
        release.set()
        assert await sync
        assert len(ids) == 1
    finally:
        release.set()
        await live.stop()


async def test_sync_batch_cap_reports_remaining_backlog(tmp_path, monkeypatch, capsys):
    from medbot import fleet_events

    program = runpy.run_path(SCRIPT)
    monkeypatch.setattr(fleet_events, "BATCH", 1)
    db = tmp_path / "preview.sqlite3"
    ledger = fleet_events.FleetRecorder(db)
    await ledger.start()
    try:
        assert ledger.record("demo", "cerber", "mission_started")
        assert ledger.record("demo", "cerber", "mission_ended")
    finally:
        await ledger.stop()
    seen = []

    def cloud(req):
        if req.url.params.get("query", "").startswith("INSERT"):
            seen.append(json.loads(req.content)["event_id"])
            return httpx.Response(200)
        return httpx.Response(200, json={"data": [{"id": seen[0]}]})

    config = {
        "CLICKHOUSE_URL": "https://standin.clickhouse.cloud",
        "CLICKHOUSE_DATABASE": "medbot",
        "CLICKHOUSE_USER": "fleet",
        "CLICKHOUSE_PASSWORD": "temporary",
    }
    assert not await program["sync_missions"](
        config, db, transport=httpx.MockTransport(cloud), max_batches=1
    )
    assert len(seen) == 1 and "PARTIAL" in capsys.readouterr().out
    assert program["spool_snapshot"](db)[0] == 1
