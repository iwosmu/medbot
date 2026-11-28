"""Launch the loopback fleet rehearsal with disposable credentials and simulated transport."""

from __future__ import annotations

import errno
import hmac
import os
import secrets
import socket
import tempfile
import threading
import webbrowser
from pathlib import Path
from uuid import uuid4

import uvicorn
from fastapi import Request
from fastapi.responses import HTMLResponse

from medbot.app import create_app
from medbot.fleet_auth import FleetAuth, hash_password
from medbot.fleet_events import FleetRecorder
from medbot.fleet_sites import SimulatedLink

HOST = "127.0.0.1"
PREFERRED_PORT = 8766
BANNER = (
    '<aside aria-label="Preview status" style="position:fixed;bottom:4px;right:4px;'
    "z-index:1000;pointer-events:none;padding:3px 7px;background:#123d33;color:white;"
    'border-radius:4px;font:12px/1.4 system-ui">Local preview · simulated robots · '
    "verification codes in Terminal</aside>"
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


def preview_app(state_dir, password, port):
    # The launcher is a separate process. Never use a user's live service credentials,
    # upload directory or station pose feed, even if their shell has exported them.
    for name in tuple(os.environ):
        if name.startswith(
            ("MEDBOT_", "CLICKHOUSE_", "TAVILY_", "GEMINI_", "GRADIUM_", "VONAGE_")
        ):
            os.environ.pop(name)
    auth = FleetAuth(
        "medic",
        hash_password(password),
        "12025550143",
        TerminalInbox(),
        cookie_name="medbot_preview_session",
    )
    app = create_app(
        SimulatedLink(),
        "",
        port,
        spawn_video=False,
        auth=auth,
        data_dir=state_dir / "missions",
        recorder=FleetRecorder(state_dir / "events.sqlite"),
    )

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
            body.replace(b"</body>", BANNER.encode() + b"</body>", 1), headers=headers
        )

    return app


def open_listener():
    # Bind first and keep this socket: the browser will open only our own listener.
    try:
        return socket.create_server((HOST, PREFERRED_PORT))
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        return socket.create_server((HOST, 0))


def main():
    try:
        listener = open_listener()
    except OSError as exc:
        raise SystemExit(f"Cannot listen on {HOST}: {exc.strerror}") from None
    port = listener.getsockname()[1]
    url = f"http://{HOST}:{port}/"
    password = secrets.token_urlsafe(9)

    class PreviewServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                print(
                    f"MedBot local preview is ready at {url}\n"
                    f"Username: medic\nPreview password: {password}\n"
                    "Enter the password in the browser. Each new six-digit code will appear here.\n"
                    "All three robots are simulated. The cloud services are offline.\n"
                    "Keep Terminal open. Press Control-C here to stop the preview.\n",
                    flush=True,
                )
                threading.Thread(
                    target=webbrowser.open_new_tab, args=(url,), daemon=True
                ).start()

    with listener, tempfile.TemporaryDirectory(prefix="medbot-preview-") as directory:
        app = preview_app(Path(directory), password, port)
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
