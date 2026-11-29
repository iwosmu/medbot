"""Configure ClickHouse for the fleet preview and verify a single synthetic event end to end."""

import argparse
import asyncio
import getpass
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / ".env"
LOCAL = "http://127.0.0.1:8123"
KEYS = (
    "CLICKHOUSE_URL",
    "CLICKHOUSE_USER",
    "CLICKHOUSE_PASSWORD",
    "CLICKHOUSE_DATABASE",
    "CLICKHOUSE_CREATE_TABLE",
)


def read_settings(path, *, environ=None):
    from starlette.config import Config

    conf = Config(
        path if path.exists() else None,
        environ=os.environ if environ is None else environ,
    )
    return {k: conf(k, default="") for k in KEYS}


def save_settings(path, values):
    # Replace only ClickHouse lines and keep credentials on an owner-only file.
    if path.is_symlink():
        raise ValueError("Choose a regular private configuration file.")
    if any("\r" in s or "\n" in s for s in values.values()):
        raise ValueError("Connection settings must each fit on a single line.")
    lines = path.read_text().splitlines() if path.exists() else []
    lines = [s for s in lines if s.partition("=")[0].strip() not in values]
    lines.extend(f"{k}='{v}'" for k, v in values.items())
    with tempfile.NamedTemporaryFile(
        mode="w", prefix=".env.", dir=path.parent, delete=False
    ) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write("\n".join(lines) + "\n")
            tmp.flush()
            os.fsync(tmp.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def checked_url(value):
    try:
        u = urlsplit(value)
        valid = (
            u.hostname
            and u.path in ("", "/")
            and not (u.username or u.password or u.query or u.fragment)
        )
        if (
            u.port == 0
            or not valid
            or not (
                u.scheme == "https"
                or (
                    u.scheme == "http"
                    and u.hostname in {"localhost", "127.0.0.1", "::1"}
                )
            )
        ):
            raise ValueError()
    except ValueError:
        raise ValueError(
            "Use the HTTPS HTTP-interface URL, or an HTTP URL on localhost."
        ) from None
    return value.rstrip("/")


def start_local(saved):
    docker = shutil.which("docker")
    if not docker:
        raise ValueError(
            "Local setup needs Docker Desktop or another running Docker Compose engine. "
            "To use ClickHouse Cloud without Docker, run this command with --cloud."
        )
    if subprocess.run(
        [docker, "info"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    ).returncode:
        raise ValueError("Start your Docker engine and retry --local.")
    # Keep the generated password across interrupted starts or image downloads.
    local_file = ROOT / ".env.clickhouse-compose"
    prior = read_settings(local_file, environ={}) if local_file.exists() else {}
    chosen = saved if saved["CLICKHOUSE_URL"].rstrip("/") == LOCAL else prior
    settings = {
        "CLICKHOUSE_URL": LOCAL,
        "CLICKHOUSE_USER": chosen.get("CLICKHOUSE_USER") or "default",
        "CLICKHOUSE_DATABASE": chosen.get("CLICKHOUSE_DATABASE") or "default",
        "CLICKHOUSE_PASSWORD": chosen.get("CLICKHOUSE_PASSWORD")
        or secrets.token_urlsafe(32),
        "CLICKHOUSE_CREATE_TABLE": "1",
    }
    save_settings(local_file, settings)
    proc = subprocess.run(
        [
            docker,
            "compose",
            "--env-file",
            os.devnull,
            "-f",
            str(ROOT / "compose.clickhouse.yml"),
            "up",
            "-d",
        ],
        cwd=ROOT,
        env={**os.environ, **settings},
        check=False,
    )
    if proc.returncode:
        raise ValueError(
            "Docker Compose could not start the project’s local ClickHouse."
        )
    return settings


async def verify(settings, *, transport=None, startup_seconds=90):
    import httpx

    from medbot.fleet_events import TABLE, FleetRecorder

    url = checked_url(settings["CLICKHOUSE_URL"])
    user = settings["CLICKHOUSE_USER"] or "default"
    password = settings["CLICKHOUSE_PASSWORD"]
    database = settings["CLICKHOUSE_DATABASE"] or "default"
    mission = "setup-" + uuid4().hex
    with tempfile.TemporaryDirectory(prefix="medbot-clickhouse-check-") as folder:
        probe = FleetRecorder(
            Path(folder) / "synthetic.sqlite3",
            clickhouse_url=url,
            database=database,
            user=user,
            password=password,
            create_table=settings["CLICKHOUSE_CREATE_TABLE"] != "0",
            transport=transport,
        )
        await probe.start()
        try:
            if not probe.record(
                mission, "setup-check", "mission_started", source="setup_check"
            ):
                raise ValueError(
                    "The disposable check database could not stage the synthetic event."
                )
            deadline = time.monotonic() + startup_seconds
            while (
                not probe.status()["exported_this_process"]
                and time.monotonic() < deadline
            ):
                if probe.status()["upload_error"] in {"ClickHouse HTTP 401", "ClickHouse HTTP 403"}:
                    break
                await asyncio.sleep(0.15)
            if not probe.status()["exported_this_process"]:
                error = (
                    probe.status()["upload_error"]
                    or probe.status()["storage_error"]
                    or "timed out"
                )
                raise ValueError(
                    f"ClickHouse did not acknowledge the synthetic INSERT ({error}). "
                    "Check the HTTPS endpoint, credentials and table privileges."
                )
            event = (await probe.timeline(mission, 1))[0]["event_id"]
            async with httpx.AsyncClient(
                auth=(user, password), transport=transport, trust_env=False, timeout=8
            ) as client:
                res = await client.post(
                    url,
                    params={
                        "database": database,
                        "param_event": event,
                        "param_mission": mission,
                        "wait_end_of_query": 1,
                        **(
                            {"select_sequential_consistency": 1}
                            if urlsplit(url).hostname.endswith(".clickhouse.cloud")
                            else {}
                        ),
                    },
                    content=(
                        f"SELECT toString(event_id) AS id FROM {TABLE} FINAL "
                        "WHERE mission_id={mission:String} AND event_id={event:UUID} "
                        "AND robot_id='setup-check' AND source='setup_check' FORMAT JSON"
                    ).encode(),
                )
                res.raise_for_status()
                if res.json()["data"] != [{"id": event}]:
                    raise ValueError(
                        "The SELECT did not return the exact synthetic event."
                    )
        finally:
            await probe.stop()
    return event


def spool_snapshot(db, through=2**63 - 1):
    # Do not create, migrate or open any patient tables. Only queue counts and opaque identifiers are needed.
    with closing(
        sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    ) as conn:
        conn.execute("BEGIN")
        before, last = conn.execute(
            "SELECT count(*), coalesce(max(row_num),0) FROM events WHERE exported=0 AND row_num<=?",
            (through,),
        ).fetchone()
        sample = conn.execute(
            "SELECT event_id,mission_id FROM events WHERE exported=0 AND row_num<=? ORDER BY row_num LIMIT 1",
            (through,),
        ).fetchone()
        if sample is None:
            sample = conn.execute(
                "SELECT event_id,mission_id FROM events WHERE exported=1 ORDER BY row_num DESC LIMIT 1"
            ).fetchone()
        return before, last, sample


async def sync_missions(
    settings, db, *, transport=None, max_batches=16, upload_seconds=95
):
    """Replay committed simulator telemetry only. Verify an original ID even on a retry after upload."""
    import httpx

    from medbot.fleet_events import TABLE, FleetRecorder, read_clickhouse_when_ready

    if (
        not settings["CLICKHOUSE_URL"]
        or not settings["CLICKHOUSE_DATABASE"]
        or not settings["CLICKHOUSE_USER"]
        or not settings["CLICKHOUSE_PASSWORD"]
    ):
        raise ValueError(
            "UNCONFIGURED — the private Cloud SQL settings are incomplete."
        )
    url = checked_url(settings["CLICKHOUSE_URL"])
    if urlsplit(url).scheme != "https" or not urlsplit(url).hostname.endswith(
        ".clickhouse.cloud"
    ):
        raise ValueError(
            "UNCONFIGURED — mission sync requires the dedicated ClickHouse Cloud HTTPS endpoint."
        )
    if not db.is_file():
        print("IDLE — the simulator has no saved telemetry queue.", flush=True)
        return True
    pending, high, sample = await asyncio.to_thread(spool_snapshot, db)
    if sample is None:
        print("IDLE — the simulator telemetry queue is empty.", flush=True)
        return True

    database, user, password = (
        settings["CLICKHOUSE_" + k] for k in ("DATABASE", "USER", "PASSWORD")
    )
    recorder = FleetRecorder(
        db,
        clickhouse_url=url,
        database=database,
        user=user,
        password=password,
        create_table=False,
    )
    print(f"Simulator outbox: {pending} pending at start.", flush=True)
    acked, issue, confirmed = 0, None, False
    async with httpx.AsyncClient(
        auth=(user, password),
        transport=transport,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(40, connect=6, write=10, pool=5),
    ) as client:
        try:
            async with asyncio.timeout(upload_seconds):
                batches, retry = 0, False
                while pending and batches < max_batches:
                    try:
                        sent = await recorder.export_batch(client, through=high)
                    except (httpx.TimeoutException, httpx.HTTPStatusError) as error:
                        temporary = isinstance(
                            error, httpx.TimeoutException
                        ) or error.response.status_code in (408, 429, 502, 503, 504)
                        if retry or not temporary:
                            raise
                        retry = True
                        await asyncio.sleep(1)
                        continue
                    if sent is None:
                        await asyncio.sleep(0.3)
                        continue
                    if not sent:
                        break
                    acked += sent
                    batches += 1
                    retry = False
        except (TimeoutError, httpx.HTTPError, sqlite3.Error, OSError) as error:
            issue = type(error).__name__
        try:
            event, mission = sample
            result = await read_clickhouse_when_ready(
                client,
                url,
                params={
                    "database": database,
                    "param_event": event,
                    "param_mission": mission,
                    "wait_end_of_query": 1,
                    "select_sequential_consistency": 1,
                },
                content=(
                    f"SELECT toString(event_id) AS id FROM {TABLE} FINAL "
                    "WHERE mission_id={mission:String} AND event_id={event:UUID} LIMIT 1 FORMAT JSON"
                ).encode(),
            )
            confirmed = result.json()["data"] == [{"id": event}]
        except (TimeoutError, httpx.HTTPError, ValueError, TypeError, KeyError):
            confirmed = False

    remaining, _, _ = await asyncio.to_thread(spool_snapshot, db)
    snapshot_left, _, _ = await asyncio.to_thread(spool_snapshot, db, high)
    print(
        f"Batch acknowledgements this run: {acked} events. Remaining local backlog: {remaining}.",
        flush=True,
    )
    print(
        "Cloud SELECT verified an original event ID."
        if confirmed
        else "Cloud SELECT did not verify the original event ID.",
        flush=True,
    )
    if issue or not confirmed:
        print(
            "FAILED — "
            + (issue or "read-back was unsuccessful")
            + ". Rerun to resume or repeat read-back.",
            flush=True,
        )
        return False
    if snapshot_left:
        print(
            f"PARTIAL — {snapshot_left} original events remain; rerun to continue.",
            flush=True,
        )
        return False
    print(
        "SYNCED — the starting backlog is acknowledged."
        if pending
        else "IDLE — the queue was already synced.",
        flush=True,
    )
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--sync",
        action="store_true",
        help="Replay existing simulator telemetry to the configured Cloud service and verify an original event.",
    )
    modes.add_argument(
        "--cloud",
        action="store_true",
        help="Enter and verify Cloud HTTPS credentials, then save them privately.",
    )
    modes.add_argument(
        "--local",
        action="store_true",
        help="Start this project's local Docker Compose service and verify it.",
    )
    modes.add_argument(
        "--admin-key",
        type=Path,
        metavar="FILE",
        help="Set up MedBot on an existing service using a ClickHouse Cloud key export.",
    )
    parser.add_argument(
        "--service", help="Existing ClickHouse Cloud service ID or exact name."
    )
    parser.add_argument(
        "--organization", help="ClickHouse Cloud organization ID or exact name."
    )
    parser.add_argument(
        "--sql-admin",
        metavar="USER",
        help="Use this service SQL administrator for setup; its password is prompted and never saved.",
    )
    args = parser.parse_args()
    if (args.service or args.organization or args.sql_admin) and not args.admin_key:
        parser.error(
            "--service, --organization and --sql-admin are used with --admin-key"
        )
    sys.path.insert(0, str(ROOT / "src"))
    try:
        import httpx
        from starlette.config import Config  # noqa: F401

        from medbot.fleet_events import FleetRecorder  # noqa: F401
    except (ImportError, SyntaxError):
        if not os.environ.get("MEDBOT_CLICKHOUSE_SETUP_RUNTIME"):
            os.environ["MEDBOT_CLICKHOUSE_SETUP_RUNTIME"] = "1"
            for runtime in (
                ROOT / ".tools/preview-runtime/bin/python",
                ROOT / ".venv/bin/python",
            ):
                if runtime.is_file():
                    os.execv(str(runtime), [str(runtime), __file__, *sys.argv[1:]])
        raise SystemExit(
            "Open the MedBot preview once to install its Python dependencies, then rerun this command."
        ) from None
    settings = read_settings(PRIVATE)
    try:
        if args.sync:
            root = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
            synced = asyncio.run(
                sync_missions(settings, root / "medbot/preview.sqlite3")
            )
            raise SystemExit(0 if synced else 1)
        if args.admin_key:
            from provision_clickhouse import configure

            settings = configure(
                args.admin_key.expanduser(),
                PRIVATE,
                service=args.service,
                organization=args.organization,
                sql_admin=args.sql_admin,
            )
        elif args.cloud:
            settings.update(
                CLICKHOUSE_URL=checked_url(
                    input("ClickHouse Cloud HTTPS URL from Connect → HTTPS: ").strip()
                ),
                CLICKHOUSE_DATABASE=input("Database [default]: ").strip() or "default",
                CLICKHOUSE_USER=input("Username [default]: ").strip() or "default",
                CLICKHOUSE_PASSWORD=getpass.getpass("ClickHouse password (hidden): "),
            )
        elif args.local:
            settings = start_local(settings)
        elif not settings["CLICKHOUSE_URL"]:
            raise ValueError(
                "ClickHouse is not configured. Use --cloud for a Cloud service or --local for Docker Compose."
            )
        event = asyncio.run(
            verify(settings)
        )
        if args.cloud or args.local or args.admin_key:
            save_settings(PRIVATE, settings)
    except httpx.HTTPStatusError as exc:
        raise SystemExit(
            f"ClickHouse setup request to {exc.request.url.host} returned HTTP {exc.response.status_code}. Check endpoint reachability and access."
        ) from None
    except (httpx.HTTPError, sqlite3.Error, OSError, UnicodeError, KeyError, TypeError):
        raise SystemExit(
            "Connection, configuration or readback failed. Check the ClickHouse HTTP interface."
        ) from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print(f"VERIFIED: ClickHouse stored and returned synthetic event {event}.")
    print(
        "Restart the MedBot preview with --services to export and review exercise telemetry."
    )


if __name__ == "__main__":
    main()
