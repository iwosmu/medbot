"""Launch the loopback fleet rehearsal with disposable credentials and simulated transport."""

from __future__ import annotations

import argparse
import errno
import getpass
import hmac
import importlib.util
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import webbrowser
from importlib.metadata import entry_points
from pathlib import Path
from uuid import uuid4

import uvicorn
from fastapi import Request
from fastapi.responses import HTMLResponse
from starlette.config import Config

from medbot.app import create_app
from medbot.fleet_auth import FleetAuth, VonageVerify, hash_password
from medbot.fleet_events import FleetRecorder
from medbot.fleet_sites import DELTA, SimulatedLink
from medbot.hub.api import GROUP
from medbot.hub.config import HubConfig

HOST = "127.0.0.1"
PREFERRED_PORT = 8766
SMS_PORT = 8767
LOCAL_ENV = Path(__file__).resolve().parents[1] / ".env"
DEMO_FLOOR = Path(__file__).resolve().parents[1] / "examples" / "demo-floor"
SERVICE_SETTINGS = (
    "GEMINI_API_KEY",
    "TAVILY_API_KEY",
    "TAVILY_ALLOWED_DOMAINS",
    "GRADIUM_API_KEY",
    "GRADIUM_VOICE_ID",
    "MEDBOT_VOICE_VOICE",
    "MEDBOT_VOICE_MODEL",
    "MEDBOT_VOICE_LANGUAGE",
    "CLICKHOUSE_URL",
    "CLICKHOUSE_DATABASE",
    "CLICKHOUSE_USER",
    "CLICKHOUSE_PASSWORD",
    "CLICKHOUSE_CREATE_TABLE",
    "MEDBOT_RECORD_POSITION",
)
BANNER = (
    '<aside aria-label="Preview status" style="position:fixed;bottom:4px;right:4px;'
    "z-index:1000;pointer-events:none;padding:4px 8px;background:#141414;color:#A6A6A6;"
    'box-shadow:inset 0 0 0 1px #262626;font:12px/1.4 system-ui">Local preview, simulated robots, '
    "{delivery}</aside>"
)


class TerminalInbox:
    """One active challenge for the preview medic, delivered only to this terminal."""

    def __init__(self):
        self.pending = None

    async def start(self, phone):
        request_id = str(uuid4())
        code = f"{secrets.randbelow(1_000_000):06d}"
        self.pending = (request_id, code)
        print(f"New preview verification code: {code}", flush=True)
        return request_id

    async def check(self, request_id, code):
        if self.pending is None or self.pending[0] != request_id:
            return False
        if not hmac.compare_digest(self.pending[1], code):
            return False
        self.pending = None
        return True


def mac_dashboard_key(secret: str) -> str:
    dashboard = "https://dashboard.vonage.com/"
    print(
        f"Open {dashboard} and sign in. Under Settings → API Settings, "
        "copy the public API Key shown in the account dropdown."
    )
    webbrowser.open_new_tab(dashboard)
    key = getpass.getpass(
        "After copying the API Key, press Return to use your clipboard for this run, "
        "or type the key here (hidden): "
    ).strip()
    if not key:
        try:
            copied = subprocess.run(
                ["/usr/bin/pbpaste"], capture_output=True, check=True, timeout=3
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            raise SystemExit(
                "Could not read the Mac clipboard. Restart --sms and enter the dashboard API Key."
            ) from None
        # Accept the usual key format from the clipboard. Other formats can be entered explicitly.
        if not re.fullmatch(rb"[0-9a-fA-F]{8}", copied):
            raise SystemExit(
                "Clipboard did not contain a recognizable API Key. Restart --sms and "
                "copy just the account key, or type it at the prompt."
            )
        key = copied.decode("ascii")
    if key == secret:
        raise SystemExit(
            "Restart --sms and select the public API Key in the account dropdown."
        )
    return key


def sms_account(env_path: Path):
    config = Config(env_path if env_path.is_file() else None, environ=os.environ)
    phone = config("MEDBOT_MEDIC_PHONE", default="")
    if not phone:
        raise SystemExit(
            "Set MEDBOT_MEDIC_PHONE in .env to the enrolled international number."
        )

    key = config("VONAGE_API_KEY", default="")
    secret = config("VONAGE_API_SECRET", default="")
    if not key or not secret:
        if not sys.stdin.isatty():
            raise SystemExit(
                "Set VONAGE_API_KEY and VONAGE_API_SECRET in .env or start --sms in Terminal."
            )
        if not key and secret and sys.platform == "darwin":
            key = mac_dashboard_key(secret)
        else:
            prompt = (
                "Vonage API key (Return to use the saved key, or enter the dashboard key; hidden): "
                if key
                else "Vonage API key (hidden): "
            )
            key = getpass.getpass(prompt).strip() or key
        if not secret:
            secret = getpass.getpass("Vonage API secret (hidden): ").strip()
        if not key or not secret:
            raise SystemExit("Both the API key and API secret are required.")

    username = config("MEDBOT_MEDIC_USERNAME", default="medic")
    password_hash = config("MEDBOT_MEDIC_PASSWORD_HASH", default="")
    password = None
    if not password_hash:
        password = secrets.token_urlsafe(12)
        password_hash = hash_password(password)
    auth = FleetAuth(
        username,
        password_hash,
        phone,
        VonageVerify(key, secret),
        cookie_name="medbot_sms_demo_session",
    )
    if not auth.configured:
        raise SystemExit(
            "Check the enrolled username, international phone number and password hash in .env."
        )
    return auth, password


def preview_app(state_dir, password, port, *, sms_auth=None, services=False, station_map=None):
    # The launcher owns this process. Opt-in partner access does not load station settings.
    settings = {}
    if services:
        config = Config(LOCAL_ENV if LOCAL_ENV.is_file() else None, environ=os.environ)
        settings = {
            key: value for key in SERVICE_SETTINGS if (value := config(key, default=""))
        }
    for name in tuple(os.environ):
        if name.startswith(
            ("MEDBOT_", "CLICKHOUSE_", "TAVILY_", "GEMINI_", "GRADIUM_", "VONAGE_")
        ):
            os.environ.pop(name)
    if services:
        os.environ.update(settings)
        root = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
        os.environ["MEDBOT_EVENTS_DB"] = str(root / "medbot/preview.sqlite3")
        # Keep consented simulator footage separate from recordings at a physical station.
        os.environ["MEDBOT_CLIPS_DIR"] = str(root / "medbot/preview-clips")
        recorder = FleetRecorder.from_env()
    else:
        recorder = FleetRecorder(state_dir / "events.sqlite")
    auth = sms_auth or FleetAuth(
        "medic",
        hash_password(password),
        "12025550143",
        TerminalInbox(),
        # Browsers share localhost cookies across ports. Give concurrent drills separate sessions.
        cookie_name=f"medbot_preview_{port}_session",
    )
    # Place edits are written beside the selected map. Keep the bundled example
    # pristine and leave a user-selected map's normal station behavior intact.
    bundled_floor = station_map is None
    if bundled_floor:
        panel_dir = state_dir / "station-floor"
        if not panel_dir.is_dir():
            shutil.copytree(DEMO_FLOOR, panel_dir)
        station_map = panel_dir / "demo-floor.yaml"
    mission_dir = state_dir / "missions"
    if settings.get("TAVILY_API_KEY") and any(
        point.value == "medbot_research:plugin" and point.dist.name == "medbot-research"
        for point in entry_points(group=GROUP, name="research")
    ):
        hub_config = HubConfig.load(mission_dir)
        hub_config.set_enabled("research", builtin=False, on=True)
        hub_config.save()
    app = create_app(
        SimulatedLink(),
        "",
        port,
        spawn_video=False,
        auth=auth,
        data_dir=mission_dir,
        maps_dir=LOCAL_ENV.parent / "maps",
        simulation_floor=station_map,
        recorder=recorder,
    )

    if bundled_floor:
        app.state.fleet.station_pose.simulation_place = DELTA

    delivery = (
        "real verification codes by SMS"
        if sms_auth
        else "verification codes in Terminal"
    )
    banner = BANNER.format(delivery=delivery).encode()

    @app.middleware("http")
    async def label_preview(request: Request, call_next):
        response = await call_next(request)
        if (
            request.method != "GET"
            or response.status_code != 200
            or not response.headers.get("content-type", "").startswith("text/html")
        ):
            return response
        body = b"".join([chunk async for chunk in response.body_iterator])
        # Retain the app's security headers when changing the document.
        headers = {
            k: v
            for k, v in response.headers.items()
            if k not in {"content-length", "etag", "last-modified", "accept-ranges"}
        }
        return HTMLResponse(
            body.replace(b"</body>", banner + b"</body>", 1), headers=headers
        )

    return app


def open_listener(preferred_port=PREFERRED_PORT):
    # Bind first and keep this socket: the browser will open only our own listener.
    try:
        return socket.create_server((HOST, preferred_port))
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        return socket.create_server((HOST, 0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sms",
        action="store_true",
        help="Send real verification codes using Vonage Verify.",
    )
    parser.add_argument(
        "--services",
        action="store_true",
        help="Use configured partner services with simulated robots and save the preview event history.",
    )
    parser.add_argument("--map", type=Path, help="Load this station map YAML into the simulated hub and planner.")
    args = parser.parse_args()
    station_map = args.map.expanduser().resolve() if args.map else None
    if station_map is not None and not station_map.is_file():
        parser.error("The station map must be an existing map YAML file.")

    from prepare_fleet_scan import DEFAULT_OUTPUT, find_release_capture, prepare_scan

    if not (DEFAULT_OUTPUT / "space.model.json").is_file() and find_release_capture():
        if importlib.util.find_spec("cv2"):
            prepare_scan(model=True)
        else:
            uv = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
            if Path(uv).is_file():
                result = subprocess.run(
                    [
                        uv,
                        "run",
                        "--locked",
                        "--group",
                        "localize",
                        "python",
                        "scripts/prepare_fleet_scan.py",
                        "--model",
                    ],
                    cwd=LOCAL_ENV.parent,
                    check=False,
                )
                if result.returncode:
                    print(
                        "Model preparation failed. The preview can display the occupancy floor map."
                    )
            if not (DEFAULT_OUTPUT / "space.yaml").is_file():
                prepare_scan()

    if args.sms:
        sms_auth, password = sms_account(LOCAL_ENV)
        username = sms_auth.username
        instructions = (
            "Signing in and requesting robot access each trigger a real Vonage SMS."
        )
    else:
        sms_auth, password = None, secrets.token_urlsafe(9)
        username = "medic"
        instructions = "Each new six-digit code will appear in this Terminal."
    password_message = (
        f"Preview password: {password}"
        if password
        else "Use your enrolled medic password."
    )

    try:
        listener = open_listener(SMS_PORT if args.sms else PREFERRED_PORT)
    except OSError as exc:
        raise SystemExit(f"Cannot listen on {HOST}: {exc.strerror}") from None
    port = listener.getsockname()[1]
    url = f"http://{HOST}:{port}/"

    class PreviewServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                if args.services:
                    services = ", ".join(
                        label
                        for label, setting in (
                            ("Gemini", "GEMINI_API_KEY"),
                            ("Tavily", "TAVILY_API_KEY"),
                            ("Gradium", "GRADIUM_API_KEY"),
                            ("ClickHouse", "CLICKHOUSE_URL"),
                        )
                        if os.getenv(setting)
                    )
                    history = f"Mission history: {os.environ['MEDBOT_EVENTS_DB']}\nConfigured services: {services or 'none'}"
                else:
                    history = "Temporary mission history. Use --services for saved history and configured partners."
                print(
                    f"MedBot local preview is ready at {url}\n"
                    f"Username: {username}\n{password_message}\n"
                    f"{instructions}\nAll three robots are simulated.\n"
                    f"{history}\n"
                    "Keep Terminal open. Press Control-C here to stop the preview.\n",
                    flush=True,
                )
                threading.Thread(
                    target=webbrowser.open_new_tab, args=(url,), daemon=True
                ).start()

    with listener, tempfile.TemporaryDirectory(prefix="medbot-preview-") as directory:
        app = preview_app(
            Path(directory), password, port, sms_auth=sms_auth, services=args.services, station_map=station_map
        )
        config = uvicorn.Config(
            app,
            host=HOST,
            port=port,
            log_level="warning",
            access_log=False,
            ws_max_size=4096,
            proxy_headers=False,
        )
        PreviewServer(config).run(sockets=[listener])


if __name__ == "__main__":
    main()
