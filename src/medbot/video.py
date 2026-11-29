"""The robot's camera in the browser.

Cerber's camera already sends H.264 over RTSP. MediaMTX takes it as it is
(no re-encoding) and hands it to the browser over WebRTC. It opens the
camera when the first viewer comes and lets go after the last one leaves.
The page asks for a WebRTC session through this server (WHEP), so the page
talks to one origin only.
"""

from __future__ import annotations

import base64
import ipaddress
import logging
import os
import re
import secrets
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx

log = logging.getLogger("medbot.video")

ROOT = Path(__file__).resolve().parents[2]
MEDIAMTX = ROOT / ".tools" / "mediamtx"
MEDIAMTX_CONFIG = ROOT / "mediamtx.yml"
PATH = "cam"  # the one MediaMTX path, see mediamtx.yml
API = "http://127.0.0.1:9997"
WHEP = f"http://127.0.0.1:8889/{PATH}/whep"

# MediaMTX needs a password for its API and for every read of a path, also on loopback (mediamtx.yml, the user
# "medbot"; Aikido 1241658529). One per medbot process: new each run, or MEDBOT_MEDIAMTX_PASS when a person sets it
# (to call the API by hand). Only this process and the MediaMTX it starts know it. medbot's API calls, its WHEP/WHIP
# proxies and its own RTSP reader and sender send it in a header, never in a command line.
API_USER = "medbot"
API_PASS = os.environ.get("MEDBOT_MEDIAMTX_PASS") or secrets.token_urlsafe(24)
# The recorder's ffmpeg reads over RTSP, and ffmpeg takes a password only in the URL, so in its command line, where
# other users of this laptop can see it (ps). So it gets a user of its own, "reader": read only, on the camera and
# the two sound paths it records, its own password each run. Never the API's.
READER_USER = "reader"
READER_PASS = secrets.token_urlsafe(24)
RTSP_HOST = "127.0.0.1:8554"


def api_auth() -> httpx.BasicAuth:
    """The credentials for MediaMTX's API (httpx)."""
    return httpx.BasicAuth(API_USER, API_PASS)


def api_auth_header() -> dict[str, str]:
    """The same credentials as one header, for a client that is not httpx (urllib)."""
    return {"Authorization": "Basic " + base64.b64encode(f"{API_USER}:{API_PASS}".encode()).decode()}


def rtsp_base() -> str:
    """medbot's own MediaMTX over RTSP, with medbot's user. For medbot's own RTSP client (voice/rtsp.py), which turns
    the user and password into a header; never for a command line."""
    return f"rtsp://{API_USER}:{API_PASS}@{RTSP_HOST}"


def reader_rtsp_base() -> str:
    """The same for the recorder's ffmpeg: the read-only user "reader"."""
    return f"rtsp://{READER_USER}:{READER_PASS}@{RTSP_HOST}"


def mediamtx_env(camera_url: str) -> dict[str, str]:
    """The environment MediaMTX starts with: the camera's address and the passwords of this run.

    MTX_AUTHINTERNALUSERS_0_*: MediaMTX's override of the first user in mediamtx.yml, "medbot";
    MTX_AUTHINTERNALUSERS_1_*: of the second, "reader".
    """
    return {**os.environ, "MTX_PATHS_CAM_SOURCE": camera_url,
            "MTX_AUTHINTERNALUSERS_0_USER": API_USER, "MTX_AUTHINTERNALUSERS_0_PASS": API_PASS,
            "MTX_AUTHINTERNALUSERS_1_USER": READER_USER, "MTX_AUTHINTERNALUSERS_1_PASS": READER_PASS}


# A session ID as MediaMTX gives them out. Checked before it goes into a URL.
SESSION_ID = re.compile(r"\A[A-Za-z0-9-]{1,64}\Z")  # \Z, not $: $ also matches before a final newline


def public_url(url: str) -> str:
    """The address as it may go into a log: scheme, host, port and path only (PR #38).

    No user name or password, and no query or fragment: a stream URL can carry a token there too.
    """
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return "(invalid camera URL)"
    if ":" in host:
        host = f"[{host}]"
    if port:
        host += f":{port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def camera_source(url: str) -> str:
    """Whose picture the camera address gives: "stand-in" on this laptop, else "robot".

    Nothing on this laptop is Cerber's camera: an address on the loopback is the stand-in's
    test picture (scripts/fake-robot.py publishes rtsp://127.0.0.1:8554/fake). Any other
    address is taken as the robot's. The panel shows the twin's view in place of a stand-in.
    """
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return "stand-in"
    try:
        return "stand-in" if ipaddress.ip_address(host).is_loopback else "robot"
    except ValueError:
        return "robot"


class Video:
    def __init__(self, camera_url: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self.camera_url = camera_url
        self.proc: subprocess.Popen | None = None
        self.problem: str | None = None
        # No proxy from the environment and no redirect: these requests go to this laptop's MediaMTX only.
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(15.0), trust_env=False, follow_redirects=False,
                                       **({"transport": transport} if transport is not None else {}))

    def start(self) -> None:
        if not MEDIAMTX.exists():
            self.problem = "MediaMTX is missing: run ./scripts/get-mediamtx.sh"
            log.warning(self.problem)
            return
        # The camera's address goes in through MediaMTX's own override of paths.cam.source; the API password too.
        self.proc = subprocess.Popen([str(MEDIAMTX), str(MEDIAMTX_CONFIG)], env=mediamtx_env(self.camera_url))
        log.info("MediaMTX started, camera %s", public_url(self.camera_url))

    async def close(self) -> None:
        await self._http.aclose()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    async def status(self) -> dict:
        s = await self.detail()
        return {k: s[k] for k in ("ok", "detail", "streaming", "viewers") if k in s}

    async def detail(self) -> dict:
        """status(), and for /api/links the packets lost when this MediaMTX reports them (else None)."""
        if self.problem:
            return {"ok": False, "detail": self.problem}
        if self.proc is not None and self.proc.poll() is not None:
            return {"ok": False, "detail": f"MediaMTX exited ({self.proc.returncode})"}
        try:
            r = await self._http.get(f"{API}/v3/paths/get/{PATH}", timeout=1.0, auth=api_auth())
        except httpx.HTTPError:
            return {"ok": False, "detail": "MediaMTX is not answering"}
        if r.status_code != 200:
            return {"ok": True, "streaming": False, "viewers": 0, "lost": None}
        info = r.json()
        lost = next((info[k] for k in ("inboundRTPPacketsLost", "rtpPacketsLost") if isinstance(info.get(k), int)), None)
        return {"ok": True, "streaming": bool(info.get("ready")), "viewers": len(info.get("readers") or []), "lost": lost}

    async def whep(self, method: str, session: str | None, body: bytes, headers: dict) -> httpx.Response:
        """Pass one WHEP request on to MediaMTX. `session` is None for the first offer."""
        if session is not None and not SESSION_ID.fullmatch(session):
            raise ValueError("invalid media session")
        url = WHEP + (f"/{session}" if session else "")
        allowed = {k: v for k, v in headers.items() if k.lower() in ("content-type", "if-match")}
        return await self._http.request(method, url, content=body, headers=allowed, auth=api_auth())  # reading "cam" needs medbot's user