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
            assert req.url.params["async_insert"] == req.url.params["wait_for_async_insert"] == "1"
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
