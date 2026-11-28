"""Test the Cloud setup boundary without contacting an account or installing a CLI."""

import hashlib
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_cloud_setup_is_resumable_and_scopes_the_gateway(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import provision_clickhouse as setup
    from check_fleet_clickhouse import read_settings

    org, service = str(uuid4()), str(uuid4())
    host = "test.example.clickhouse.cloud"
    key_file = tmp_path / "admin.txt"
    key_file.write_text(
        "CLICKHOUSE_CLOUD_API_KEY=fake-id\nCLICKHOUSE_CLOUD_API_SECRET=fake-secret\n"
    )
    private_env = tmp_path / ".env"
    private_env.write_text("TAVILY_API_KEY=unrelated-test-fixture\n")
    management_calls = []
    statements = []
    fail_grant = True

    def cloud(request):
        assert request.url.host == "api.clickhouse.cloud" and request.method == "GET"
        assert request.headers.get("authorization", "").startswith("Basic ")
        management_calls.append(request.url.path)
        data = {
            "/v1/organizations": [{"id": org, "name": "test"}],
            f"/v1/organizations/{org}/services": [{"id": service, "name": "MedBot"}],
            f"/v1/organizations/{org}/services/{service}": {
                "endpoints": [{"protocol": "https", "host": host, "port": 8443}]
            },
        }
        return httpx.Response(200, json={"result": data[request.url.path]})

    def fake_cli(command, **kwargs):
        assert "fake-id" not in command and "fake-secret" not in command
        assert kwargs["env"]["CLICKHOUSE_CLOUD_API_KEY"] == "fake-id"
        assert "CLICKHOUSE_CLOUD_QUERY_HOST" not in kwargs["env"]
        assert command[1:] == [
            "cloud",
            "clickhouse",
            "query",
            service,
            "--org-id",
            org,
            "--queries-file",
            "-",
        ]
        q = kwargs["input"].strip()
        statements.append(q)
        return subprocess.CompletedProcess(
            command, int(fail_grant and q.startswith("GRANT ")), "", ""
        )

    monkeypatch.setenv("CLICKHOUSE_CLOUD_QUERY_HOST", "not-a-service.invalid")
    monkeypatch.setattr(setup, "cli_binary", lambda _: "fake-cli")
    monkeypatch.setattr(setup.subprocess, "run", fake_cli)
    transport = httpx.MockTransport(cloud)
    with pytest.raises(ValueError, match="grant event access"):
        setup.configure(key_file, private_env, transport=transport)
    fail_grant = False
    settings = setup.configure(key_file, private_env, transport=transport)
    assert len(management_calls) == 6 and statements[:4] == statements[4:]
    assert statements[1].startswith(
        "CREATE TABLE IF NOT EXISTS medbot.medbot_fleet_events"
    )
    assert "ReplacingMergeTree" in statements[1]
    assert (
        settings["CLICKHOUSE_CREATE_TABLE"] == "0"
        and settings["CLICKHOUSE_DATABASE"] == "medbot"
    )
    assert settings["CLICKHOUSE_URL"] == "https://" + host + ":8443"
    app_user = settings["CLICKHOUSE_USER"]
    assert (
        statements[3]
        == "GRANT SELECT, INSERT ON medbot.medbot_fleet_events TO " + app_user
    )
    password = settings["CLICKHOUSE_PASSWORD"]
    assert password not in str(statements)
    assert hashlib.sha256(password.encode()).hexdigest() in statements[2]
    state = tmp_path / (".env.clickhouse-setup-" + service)
    assert state.stat().st_mode & 0o777 == 0o600
    assert (
        read_settings(state, environ={}) == settings
        and "fake-secret" not in state.read_text()
    )
    assert private_env.read_text() == "TAVILY_API_KEY=unrelated-test-fixture\n"


def test_service_selection_and_https_validation(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import provision_clickhouse as setup

    a, b = [{"id": str(uuid4()), "name": n} for n in ("first", "second")]
    with pytest.raises(ValueError, match="Select one --service"):
        setup.select_resource([a, b], "service")
    assert setup.select_resource([a, b], "service", "second") == b["id"]
    with pytest.raises(ValueError, match="No existing"):
        setup.select_resource([], "service")
    with pytest.raises(ValueError, match="HTTPS"):
        setup.service_endpoint(
            {
                "endpoints": [
                    {
                        "protocol": "https",
                        "host": "bad.clickhouse.cloud.evil.invalid",
                        "port": 8443,
                    }
                ]
            }
        )


@pytest.mark.parametrize("refused", [False, True])
def test_direct_admin_fallback_is_transient_and_detects_late_sql_errors(
    monkeypatch, refused
):
    import base64

    monkeypatch.syspath_prepend(str(SCRIPTS))
    import provision_clickhouse as setup

    values = {
        "CLICKHOUSE_URL": "https://demo.us-east-1.aws.clickhouse.cloud:8443",
        "CLICKHOUSE_USER": "medbot_fleet_1234567890abcdef",
        "CLICKHOUSE_PASSWORD": "runtime-fake",
    }
    monkeypatch.setattr(setup.getpass, "getpass", lambda _: "sql-admin-fake")
    calls = []

    def handle(request):
        assert request.url.copy_with(query=None) == httpx.URL(values["CLICKHOUSE_URL"])
        assert (
            request.headers["authorization"]
            == "Basic " + base64.b64encode(b"my-admin:sql-admin-fake").decode()
        )
        assert (
            b"sql-admin-fake" not in request.content
            and b"runtime-fake" not in request.content
        )
        assert request.url.params["wait_end_of_query"] == "1"
        calls.append(request.content)
        if refused and request.content.startswith(b"GRANT "):
            return httpx.Response(
                200,
                headers={"X-ClickHouse-Exception-Code": "497"},
                text="access denied",
            )
        return httpx.Response(200)

    transport = httpx.MockTransport(handle)
    if refused:
        with pytest.raises(ValueError, match="grant event access"):
            setup.run_direct_schema(values, "my-admin", transport=transport)
    else:
        setup.run_direct_schema(values, "my-admin", transport=transport)
    assert len(calls) == 4 and calls[0] == b"CREATE DATABASE IF NOT EXISTS medbot"
