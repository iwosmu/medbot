"""The voice link: the operator talks with the person through the phone on the robot (issue #6).

Two sound paths on medbot's MediaMTX, named as phone/README.md designs them:

    phone-mic      the phone's microphone; the operator's page listens to it
    phone-speaker  the operator's microphone; the phone plays it

The operator's card on the panel (src/medbot/static/panel/voice/) gets both
over WebRTC, through this server, so the page talks to one origin only: it
listens with WHEP and talks with WHIP. The card also shows the robot's
camera: /voice/operator/watch passes on to the same MediaMTX path as the
drive page's /whep. The phone app will use RTSP on the two sound paths; that
part of the app is not built. Until it is, /voice/phone is a stand-in for
the phone in a second tab of this laptop's browser: it proves the card and
the server, not the phone's RTSP.

What is said is also written down (interview.py): while an interview is
on, this server reads the two sound paths itself and has them turned into
text (stt.py). The card asks for the text at /voice/operator/transcript.

Nothing here imports medbot.drive or medbot.lite3: sound never moves the robot.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Awaitable, Callable

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from ..video import SESSION_ID, Video
from .interview import Transcripts

log = logging.getLogger("medbot.voice")

STATIC = Path(__file__).parent.parent / "static" / "panel" / "voice"
MEDIAMTX = "http://127.0.0.1:8889"  # its WebRTC door, see mediamtx.yml
API = "http://127.0.0.1:9997"
MIC, SPEAKER = "phone-mic", "phone-speaker"
# Which path each end listens to and talks into. The operator also watches the robot's camera.
ENDS = {
    "operator": {"listen": MIC, "talk": SPEAKER, "watch": "cam"},
    "phone": {"listen": SPEAKER, "talk": MIC},  # the stand-in tab
}
PROTOCOL = {"listen": "whep", "talk": "whip", "watch": "whep"}
NO_STORE = {"Cache-Control": "no-store"}


def _nowhere(kind: str, data: dict) -> None:
    """The mission log, when mount() was given none."""


def mount(
    app: FastAPI,
    guard: Callable[[Request], str],
    shutdown: list[Callable[[], Awaitable[None]]],
    *,
    data_dir: Path,
    relay: Video,
    simulation: bool = False,
    emit: Callable[[str, dict], None] = _nowhere,
) -> None:
    """Add the voice pages and routes. 'guard' raises 403 for a request that is not from medbot's own page.
    'data_dir': the mission folder; interviews go into its "interviews". 'emit' appends to the mission log."""
    http = httpx.AsyncClient(timeout=httpx.Timeout(15.0), auth=relay.credentials, trust_env=False)
    transcripts = Transcripts(Path(data_dir) / "interviews", emit, credentials=relay.credentials)
    app.state.transcripts = transcripts
    sessions: dict[str, tuple[Request, str]] = {}
    interview_owner: tuple[Request, str] | None = None
    monitor: asyncio.Task | None = None
    interview_lock = asyncio.Lock()

    def available():
        if simulation or not relay.running:
            raise HTTPException(503, "Station voice relay is offline")

    def valid(owner):
        try:
            return guard(owner[0]) == owner[1]
        except HTTPException:
            return False

    async def drop(url):
        try:
            response = await http.delete(url, timeout=2.0)
        except httpx.HTTPError:
            return
        if response.is_success or response.status_code in (404, 410):
            sessions.pop(url, None)

    async def enforce():
        nonlocal interview_owner
        while sessions or interview_owner:
            await asyncio.sleep(0.25)
            async with interview_lock:
                if interview_owner and not valid(interview_owner):
                    await transcripts.stop()
                    interview_owner = None
                elif not transcripts.on:
                    interview_owner = None
            expired = [url for url, owner in sessions.items() if not valid(owner)]
            await asyncio.gather(*(drop(url) for url in expired))

    def watch_grants():
        nonlocal monitor
        if monitor is None or monitor.done():
            monitor = asyncio.create_task(enforce())

    async def close():
        if monitor:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        try:
            await transcripts.stop()
            await asyncio.gather(*(drop(url) for url in list(sessions)))
        finally:
            await http.aclose()

    shutdown.append(close)

    def target(end: str, way: str) -> str:
        if end not in ENDS or way not in ENDS[end]:
            raise HTTPException(404, "no such voice route")
        path = relay.path if way == "watch" else ENDS[end][way]
        return f"{MEDIAMTX}/{path}/{PROTOCOL[way]}"

    async def taken(path: str) -> bool:
        """Does somebody send on this path already? When MediaMTX cannot say, no: it will refuse by itself."""
        try:
            r = await http.get(f"{API}/v3/paths/get/{path}", timeout=1.0)
            return r.status_code == 200 and bool(r.json().get("source"))
        except (httpx.HTTPError, ValueError):
            return False

    async def signal(request: Request, method: str, end: str, way: str, session: str | None) -> Response:
        """Pass one WHEP or WHIP request on to MediaMTX. 'session' is None for the first offer."""
        owner = (request, guard(request))
        url = target(end, way)
        available()
        # One operator at a time. MediaMTX would take a second page's offer and drop it a moment later
        # (overridePublisher: no), and that page would come and go for ever: it is told so here, plainly.
        if session is None and (end, way) == ("operator", "talk") and await taken(SPEAKER):
            raise HTTPException(409, "another page is already talking to the phone")
        if session is not None:
            if not SESSION_ID.match(session):
                raise HTTPException(404, "no such voice session")
            url += f"/{session}"
            if url not in sessions or sessions[url][1] != owner[1]:
                raise HTTPException(404, "Unknown voice session")
        passed = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "if-match")}
        try:
            body = await request.body()
            if not valid(owner):
                raise HTTPException(403, "Robot verification expired")
            r = await http.request(method, url, content=body, headers=passed)
        except httpx.HTTPError as e:  # MediaMTX missing or not up yet
            raise HTTPException(503, f"no sound server: {type(e).__name__}") from None
        headers = {k: r.headers[k] for k in ("content-type", "etag", "accept-patch") if k in r.headers}
        if method == "POST" and r.status_code == 201:
            key = r.headers.get("location", "").rstrip("/").rsplit("/", 1)[-1]
            if not SESSION_ID.fullmatch(key):
                raise HTTPException(502, "Invalid voice signaling response")
            url += f"/{key}"
            sessions[url] = owner
            watch_grants()
            headers["Location"] = f"/voice/{end}/{way}/{key}"
        if method == "DELETE" and r.is_success:
            sessions.pop(url, None)
        if not valid(owner):
            if method == "POST" and url in sessions:
                await drop(url)
            raise HTTPException(403, "Robot verification expired")
        return Response(r.content, status_code=r.status_code, headers=headers)

    @app.get("/voice")
    async def operator_page(request: Request) -> RedirectResponse:
        guard(request)
        return RedirectResponse("/panel", 307, headers=NO_STORE)  # the voice link is a card on the operator's panel

    @app.get("/voice/phone")
    async def stand_in_page(request: Request) -> FileResponse:
        guard(request)
        return FileResponse(STATIC / "phone.html", headers=NO_STORE)

    @app.post("/voice/operator/take")  # before the route below, which would read "take" as a way
    async def take_the_line(request: Request) -> dict:
        """End the page that talks to the phone now, so that the page that asks can talk instead.

        Only a person's press on the operator's page asks for this. It is the way out when the first
        page died without ending its link: MediaMTX keeps such a session for about half a minute.
        """
        owner = (request, guard(request))
        available()
        try:
            r = await http.get(f"{API}/v3/paths/get/{SPEAKER}", timeout=1.0)
            source = r.json().get("source") if r.status_code == 200 else None
            if not valid(owner):
                raise HTTPException(403, "Robot verification expired")
            ended = False
            if isinstance(source, dict) and source.get("type") == "webRTCSession" and isinstance(source.get("id"), str) and SESSION_ID.match(source["id"]):
                ended = (await http.post(f"{API}/v3/webrtcsessions/kick/{source['id']}", timeout=2.0)).status_code == 200
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "the sound server is not answering") from None
        return {"ended": ended}

    # --- the interview as text: before the route below, which would read "transcript" as a way ---

    @app.get("/voice/operator/transcript")
    async def transcript(request: Request) -> dict:
        """The interview so far: its turns in the order they were spoken, the one being spoken too ("final": false)."""
        guard(request)
        transcripts.asked()
        return transcripts.snapshot()

    @app.post("/voice/operator/transcript")
    async def transcript_on_off(request: Request) -> dict:
        """{"on": true} starts an interview with the operator's link, {"on": false} ends and saves it."""
        nonlocal interview_owner
        owner = (request, guard(request))
        try:
            body = json.loads(await request.body())
            on = body["on"]
        except (ValueError, KeyError, TypeError):
            raise HTTPException(422, 'the body must be {"on": true} or {"on": false}') from None
        if not isinstance(on, bool):
            raise HTTPException(422, '"on" must be true or false')
        async with interview_lock:
            if not valid(owner):
                raise HTTPException(403, "Robot verification expired")
            if on:
                available()
                if interview_owner is not None and not valid(interview_owner):
                    await transcripts.stop()
                    interview_owner = None
                if not transcripts.on:
                    await transcripts.start()
                    if transcripts.on:
                        interview_owner = owner
                        watch_grants()
                if not valid(owner):
                    if interview_owner == owner:
                        await transcripts.stop()
                        interview_owner = None
                    raise HTTPException(403, "Robot verification expired")
            else:
                await transcripts.stop()
                interview_owner = None
        return transcripts.snapshot()

    @app.post("/voice/{end}/{way}")
    async def offer(request: Request, end: str, way: str) -> Response:
        return await signal(request, "POST", end, way, None)

    @app.patch("/voice/{end}/{way}/{session}")
    async def patch(request: Request, end: str, way: str, session: str) -> Response:
        return await signal(request, "PATCH", end, way, session)

    @app.delete("/voice/{end}/{way}/{session}")
    async def hang_up(request: Request, end: str, way: str, session: str) -> Response:
        return await signal(request, "DELETE", end, way, session)

    @app.get("/api/voice")
    async def status(request: Request) -> dict:
        """What MediaMTX has on the two paths: is anyone sending, in which format, and how many listen."""
        owner = (request, guard(request))
        if simulation or not relay.running:
            return {"ok": False, "detail": "Station voice relay is offline"}
        out: dict = {"ok": True}
        for name in (MIC, SPEAKER):
            try:
                r = await http.get(f"{API}/v3/paths/get/{name}", timeout=1.0)
            except httpx.HTTPError:
                return {"ok": False, "detail": "the sound server is not answering"}
            info = r.json() if r.status_code == 200 else {}
            out[name] = {
                "sending": bool(info.get("ready")),
                "tracks": [str(t) for t in info.get("tracks") or []],
                "listeners": len(info.get("readers") or []),
            }
        if not valid(owner):
            raise HTTPException(403, "Robot verification expired")
        return out
