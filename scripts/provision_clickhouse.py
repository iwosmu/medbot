"""Provision the MedBot database on an existing ClickHouse Cloud service."""

from __future__ import annotations

import fcntl
import getpass
import hashlib
import io
import os
import platform
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
from uuid import UUID

import httpx
from starlette.config import Config

from medbot.fleet_events import SCHEMA, TABLE

CLOUD = "https://api.clickhouse.cloud/v1"
DATABASE = "medbot"
KEY_NAMES = ("CLICKHOUSE_CLOUD_API_KEY", "CLICKHOUSE_CLOUD_API_SECRET")
CLI_VERSION = "v0.6.0"


def admin_keys(path):
    if not path.is_file():
        raise ValueError("The ClickHouse Cloud key export file could not be opened.")
    cfg = Config(path, environ={})
    keys = {key: cfg(key, default="") for key in KEY_NAMES}
    if not all(keys.values()):
        raise ValueError(
            "Choose a ClickHouse Cloud key export with its key ID and secret."
        )
    return keys


def select_resource(resources, resource, selected=None):
    if not isinstance(resources, list):
        raise TypeError("The Cloud API returned an unexpected resource list.")
    if selected:
        choices = [v for v in resources if selected in (v["id"], v["name"])]
    elif resource == "service":
        named = [v for v in resources if v["name"].lower() == "medbot"]
        choices = named or resources
    else:
        choices = resources
    if len(choices) != 1:
        available = ", ".join(f"{v['name']} ({v['id']})" for v in resources)
        if not available:
            raise ValueError(
                f"No existing ClickHouse Cloud {resource} available to this key."
            )
        raise ValueError(
            f"Select one --{resource} by ID or exact name. Available: {available}"
        )
    return str(UUID(choices[0]["id"]))


def service_endpoint(service):
    for endpoint in service.get("endpoints", []):
        if endpoint.get("protocol") != "https":
            continue
        host = endpoint["host"]
        port = int(endpoint["port"])
        if (
            not re.fullmatch(r"[a-zA-Z0-9.-]+\.clickhouse\.cloud", host)
            or not 0 < port < 65536
        ):
            continue
        return f"https://{host}:{port}"
    raise ValueError(
        "The selected service does not advertise a ClickHouse Cloud HTTPS endpoint."
    )


def discover(keys, organization, service, *, transport=None):
    with httpx.Client(
        auth=tuple(keys[k] for k in KEY_NAMES),
        trust_env=False,
        follow_redirects=False,
        timeout=20,
        transport=transport,
    ) as http:

        def get(path):
            try:
                response = http.get(CLOUD + path)
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise ValueError(
                    f"ClickHouse Cloud discovery returned HTTP {exc.response.status_code}. Check the key's organizations and services permissions."
                ) from None
            except httpx.RequestError as exc:
                raise ValueError(
                    f"ClickHouse Cloud discovery could not reach api.clickhouse.cloud ({type(exc).__name__})."
                ) from None
            return response.json()["result"]

        org = select_resource(get("/organizations"), "organization", organization)
        services_path = f"/organizations/{org}/services"
        sid = select_resource(get(services_path), "service", service)
        return org, sid, service_endpoint(get(f"{services_path}/{sid}"))


def cli_binary(directory):
    """Use an installed CLI or verify the pinned release in a temporary directory."""
    existing = shutil.which("clickhousectl")
    if existing:
        return existing
    machine = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64"}.get(
        platform.machine()
    )
    system = {"Darwin": "apple-darwin", "Linux": "unknown-linux-musl"}.get(
        platform.system()
    )
    if not (machine and system):
        raise ValueError(
            "Install clickhousectl v0.6 or later to provision the service on this platform."
        )
    filename = f"clickhousectl-{machine}-{system}-{CLI_VERSION}.tar.gz"
    with httpx.Client(follow_redirects=True, trust_env=False, timeout=60) as http:
        sums = http.get(
            f"https://github.com/ClickHouse/clickhousectl/releases/download/{CLI_VERSION}/SHA256SUMS"
        )
        sums.raise_for_status()
        expected = re.search(
            r"^([0-9a-fA-F]{64})\s+\*?" + re.escape(filename) + "$",
            sums.text,
            re.MULTILINE,
        )
        if not expected:
            raise ValueError(
                "No SHA256 checksum for this platform in the official ClickHouse release."
            )
        download = http.get("https://builds.clickhouse.com/clickhousectl/" + filename)
        download.raise_for_status()
        if hashlib.sha256(download.content).hexdigest() != expected[1].lower():
            raise ValueError(
                "The downloaded ClickHouse CLI did not match its release checksum."
            )
    with tarfile.open(fileobj=io.BytesIO(download.content), mode="r:gz") as archive:
        binaries = [
            m for m in archive if m.isfile() and Path(m.name).name == "clickhousectl"
        ]
        if len(binaries) != 1:
            raise ValueError(
                "The verified ClickHouse archive did not contain one CLI binary."
            )
        target = directory / "clickhousectl"
        with archive.extractfile(binaries[0]) as source, target.open("xb") as output:
            shutil.copyfileobj(source, output)
        target.chmod(0o700)
    return str(target)


def schema_statements(settings):
    user = settings["CLICKHOUSE_USER"]
    if not re.fullmatch(r"medbot_fleet_[0-9a-f]{16}", user):
        raise ValueError("Invalid dedicated gateway user in the private setup record.")
    digest = hashlib.sha256(settings["CLICKHOUSE_PASSWORD"].encode()).hexdigest()
    return [
        ("create database", "CREATE DATABASE IF NOT EXISTS medbot"),
        (
            "create event table",
            SCHEMA.replace(f"EXISTS {TABLE} (", f"EXISTS medbot.{TABLE} (", 1),
        ),
        (
            "create gateway user",
            f"CREATE USER IF NOT EXISTS {user} IDENTIFIED WITH sha256_hash BY '{digest}'",
        ),
        ("grant event access", f"GRANT SELECT, INSERT ON medbot.{TABLE} TO {user}"),
    ]


def run_schema(keys, org, sid, settings, work):
    # The CLI creates its service query binding if required. Its protected input is
    # carried on stdin. Only the derived password hash enters ClickHouse SQL.
    cli = cli_binary(work)
    child_env = {
        k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR") if k in os.environ
    }
    child_env.update(keys)
    for label, statement in schema_statements(settings):
        command = [
            cli,
            "cloud",
            "clickhouse",
            "query",
            sid,
            "--org-id",
            org,
            "--queries-file",
            "-",
        ]
        try:
            result = subprocess.run(
                command,
                cwd=work,
                env=child_env,
                input=statement,
                capture_output=True,
                text=True,
                timeout=100,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ValueError(
                f"Timed out during '{label}'. Rerun to resume with the saved SQL identity."
            ) from None
        if result.returncode:
            # CLI diagnostics can contain SQL and key metadata. Only surface known error codes.
            code = re.search(
                r"\b(query_key_bind_forbidden|query_key_bound_rejected|auth_required|query_timeout|ACCESS_DENIED)\b",
                result.stderr,
            )
            reason = code[0] if code else f"exit {result.returncode}"
            raise ValueError(
                f"Cloud setup could not {label} ({reason}). Check the service's Query API role. To use an existing SQL administrator, rerun with --sql-admin USER. An installed clickhousectl must support 'cloud clickhouse query'."
            )


def run_direct_schema(settings, user, *, transport=None):
    url = settings["CLICKHOUSE_URL"]
    password = getpass.getpass(
        f"Password for SQL administrator {user} on {url} (hidden): "
    )
    if not password:
        raise ValueError(
            "An existing SQL administrator's password is required for --sql-admin."
        )
    with httpx.Client(
        auth=(user, password),
        timeout=60,
        trust_env=False,
        follow_redirects=False,
        transport=transport,
    ) as http:
        for label, statement in schema_statements(settings):
            res = http.post(
                url, params={"wait_end_of_query": "1"}, content=statement.encode()
            )
            if (
                res.status_code != 200
                or res.headers.get("X-ClickHouse-Exception-Code", "0") != "0"
                or res.content.strip()
            ):
                raise ValueError(
                    f"SQL administrator could not {label} (HTTP {res.status_code}). Check the SQL grants and the service's network access settings."
                )


def configure(
    keys_file,
    private,
    *,
    service=None,
    organization=None,
    sql_admin=None,
    transport=None,
):
    from check_fleet_clickhouse import read_settings, save_settings

    keys = admin_keys(keys_file)
    org, sid, url = discover(keys, organization, service, transport=transport)
    print(f"Preparing medbot.{TABLE} on {url}.", flush=True)
    state = private.parent / (".env.clickhouse-setup-" + sid)
    with tempfile.TemporaryDirectory(prefix="medbot-cloud-") as tmp:
        lock = state.with_name(state.name + ".lock")
        with lock.open("a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            if not state.exists():
                settings = {
                    "CLICKHOUSE_URL": url,
                    "CLICKHOUSE_DATABASE": DATABASE,
                    "CLICKHOUSE_USER": "medbot_fleet_" + secrets.token_hex(8),
                    "CLICKHOUSE_PASSWORD": secrets.token_urlsafe(36),
                    "CLICKHOUSE_CREATE_TABLE": "0",
                }
                save_settings(state, settings)
            settings = read_settings(state, environ={})
            if (
                settings["CLICKHOUSE_URL"] != url
                or settings["CLICKHOUSE_DATABASE"] != DATABASE
                or settings["CLICKHOUSE_CREATE_TABLE"] != "0"
                or not settings["CLICKHOUSE_PASSWORD"]
            ):
                raise ValueError(
                    "The private setup record differs from this Cloud service."
                )
            if sql_admin:
                run_direct_schema(settings, sql_admin, transport=transport)
            else:
                run_schema(keys, org, sid, settings, Path(tmp))
    return settings
