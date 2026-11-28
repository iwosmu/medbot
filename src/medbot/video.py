"""The robot's camera in the browser.

Cerber's camera already sends H.264 over RTSP. MediaMTX takes it as it is
(no re-encoding) and hands it to the browser over WebRTC. It opens the
camera when the first viewer comes and lets go after the last one leaves.
The page asks for a WebRTC session through this server (WHEP), so the page
talks to one origin only.
"""

from __future__ import annotations

import base64
import hashlib
import logging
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
API = "http://127.0.0.1:9997"
SIGNALING = "http://127.0.0.1:8889"
FAKE_SOURCES = {f"rtsp://{host}:8554/fake" for host in ("127.0.0.1", "localhost", "[::1]")}

# A session ID as MediaMTX gives them out. Checked before it goes into a URL.
SESSION_ID = re.compile(r"\A[A-Za-z0-9-]{1,64}\Z")  # \Z, not $: $ also matches before a final newline


def public_url(url: str) -> str:
    """Keep only the camera scheme, host, port and path in gateway logs."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return "(invalid camera URL)"
    if ":" in host:
        host = f"[{host}]"
    if port:
        host += f":{port}"
    # Stream URLs can also carry credentials in their query or fragment.
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


class Video:
    def __init__(self, camera_url: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self.camera_url = camera_url
        self._path = "fake" if camera_url in FAKE_SOURCES else "cam"
        self._password = secrets.token_urlsafe(32)
        self.proc: subprocess.Popen | None = None
        self.problem: str | None = None
        self._http = httpx.AsyncClient(auth=("gateway", self._password), timeout=15.0, trust_env=False,
                                       follow_redirects=False, transport=transport)

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def path(self) -> str:
        return self._path

    @property
    def credentials(self) -> tuple[str, str]:
        return ("gateway", self._password)

    def start(self) -> None:
        if not MEDIAMTX.exists():
            self.problem = "MediaMTX is missing: run ./scripts/get-mediamtx.sh"
            log.warning(self.problem)
            return
        # The child receives no parent credentials or inherited MTX_* overrides.
        digest = base64.b64encode(hashlib.sha256(self._password.encode()).digest()).decode("ascii")
        env = {
            "MTX_PATHS_CAM_SOURCE": self.camera_url,
            "MTX_AUTHINTERNALUSERS_0_USER": "gateway",
            "MTX_AUTHINTERNALUSERS_0_PASS": f"sha256:{digest}",
            "MTX_AUTHINTERNALUSERS_0_IPS": "127.0.0.1,::1",
            "MTX_AUTHINTERNALUSERS_0_PERMISSIONS_0_ACTION": "read",
            "MTX_AUTHINTERNALUSERS_0_PERMISSIONS_0_PATH": self._path,
            "MTX_AUTHINTERNALUSERS_0_PERMISSIONS_1_ACTION": "api",
        }
        for index, (action, path) in enumerate(
            ((action, path) for path in ("phone-mic", "phone-speaker") for action in ("read", "publish")), start=2
        ):
            env[f"MTX_AUTHINTERNALUSERS_0_PERMISSIONS_{index}_ACTION"] = action
            env[f"MTX_AUTHINTERNALUSERS_0_PERMISSIONS_{index}_PATH"] = path
        if self._path == "fake":
            env.update({
                "MTX_AUTHINTERNALUSERS_1_USER": "any",
                "MTX_AUTHINTERNALUSERS_1_IPS": "127.0.0.1,::1",
                "MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_ACTION": "publish",
                "MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_PATH": "fake",
            })
        self.proc = subprocess.Popen([str(MEDIAMTX), str(MEDIAMTX_CONFIG)], env=env)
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
        if self.proc is None or self.proc.poll() is not None:
            return {"ok": False, "detail": "MedBot camera relay is offline"}
        try:
            r = await self._http.get(f"{API}/v3/paths/get/{self._path}", timeout=1.0)
        except httpx.HTTPError:
            return {"ok": False, "detail": "MediaMTX is not answering"}
        if r.status_code == 404:
            return {"ok": True, "streaming": False, "viewers": 0, "lost": None}
        if r.status_code != 200:
            return {"ok": False, "detail": "Camera relay status unavailable"}
        info = r.json()
        lost = next((info[k] for k in ("inboundRTPPacketsLost", "rtpPacketsLost") if isinstance(info.get(k), int)), None)
        return {"ok": True, "streaming": bool(info.get("ready")), "viewers": len(info.get("readers") or []), "lost": lost}

    async def whep(self, method: str, session: str | None, body: bytes, headers: dict) -> httpx.Response:
        """Pass one WHEP request on to MediaMTX. `session` is None for the first offer."""
        if self.proc is None or self.proc.poll() is not None:
            raise RuntimeError("MedBot camera relay is offline")
        if session is not None and not SESSION_ID.fullmatch(session):
            raise ValueError("invalid media session")
        url = f"{SIGNALING}/{self._path}/whep" + (f"/{session}" if session else "")
        allowed = {k: v for k, v in headers.items() if k.lower() in ("content-type", "if-match")}
        return await self._http.request(method, url, content=body, headers=allowed)
