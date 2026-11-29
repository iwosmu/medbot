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

When the medic has stopped talking, the robot can talk with the person by
itself (robot.py): the operator hands the conversation over with a switch
(/voice/operator/handover). Its voice goes out on a third path,

    phone-robot          the robot's own voice, at its own pace; the operator's page plays it
    phone-robot-ahead    the same voice, each line sent as soon as it is made; the phone holds the line and plays it

which this server sends on itself.

Nothing here imports medbot.drive or medbot.lite3: sound never moves the robot.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Awaitable, Callable

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from ..video import PATH as CAMERA, SESSION_ID, api_auth
from .interview import Transcripts
from .robot import AHEAD as ROBOT_AHEAD, PATH as ROBOT, Robot

log = logging.getLogger("medbot.voice")

STATIC = Path(__file__).parent.parent / "static" / "panel" / "voice"
MEDIAMTX = "http://127.0.0.1:8889"  # its WebRTC door, see mediamtx.yml
API = "http://127.0.0.1:9997"
MIC, SPEAKER = "phone-mic", "phone-speaker"
# Which path each end listens to and talks into. The operator also watches the robot's camera.
ENDS = {
    "operator": {"listen": MIC, "talk": SPEAKER, "watch": CAMERA, "robot": ROBOT},
    "phone": {"listen": SPEAKER, "talk": MIC, "robot": ROBOT},  # the stand-in tab
}
PROTOCOL = {"listen": "whep", "talk": "whip", "watch": "whep", "robot": "whep"}
NO_STORE = {"Cache-Control": "no-store"}
OFFLINE_SHOWN = 5  # the phone's finds the card shows, the newest first


def _nowhere(kind: str, data: dict) -> None:
    """The mission log, when mount() was given none."""


def mount(
    app: FastAPI,
    guard: Callable[[Request], None],
    shutdown: list[Callable[[], Awaitable[None]]],
    *,
    data_dir: Path,
    emit: Callable[[str, dict], None] = _nowhere,
    phone=None,
    media_enabled: bool = True,
) -> None:
    """Add the voice pages and routes. 'guard' raises 403 for a request that is not from medbot's own page.
    'data_dir': the mission folder; interviews go into its "interviews". 'emit' appends to the mission log.
    'phone': medbot's phone listener (phonepose.PhonePose), for the interview without connection: its ack carries
    the card's switch, its pose the phone's interview state. The phone's finds come by phonefind.py
    (app.state.phone_find, set by phonefind.mount after this)."""
    if not media_enabled:
        phone = None
    http = httpx.AsyncClient(timeout=httpx.Timeout(15.0))
    shutdown.append(http.aclose)
    transcripts = Transcripts(Path(data_dir) / "interviews", emit)
    robot = Robot(transcripts, emit)
    shutdown.append(robot.stop)
    shutdown.append(transcripts.stop)  # the interview in hand is saved when medbot stops
    app.state.transcripts = transcripts
    app.state.robot = robot
    interviews_dir = Path(data_dir) / "interviews"

    def guard_media(request: Request) -> None:
        guard(request)
        if not media_enabled:
            raise HTTPException(503, "The station audio link is off in this simulation.")

    def said() -> dict:
        return transcripts.snapshot() | {"robot": robot.snapshot()}

    async def on_or_off(request: Request) -> bool:
        try:
            on = json.loads(await request.body())["on"]
        except (ValueError, KeyError, TypeError, RecursionError):  # RecursionError: JSON nested thousands deep
            raise HTTPException(422, 'the body must be {"on": true} or {"on": false}') from None
        if not isinstance(on, bool):
            raise HTTPException(422, '"on" must be true or false')
        return on

    def target(end: str, way: str) -> str:
        if end not in ENDS or way not in ENDS[end]:
            raise HTTPException(404, "no such voice route")
        return f"{MEDIAMTX}/{ENDS[end][way]}/{PROTOCOL[way]}"

    async def taken(path: str) -> bool:
        """Does somebody send on this path already? When MediaMTX cannot say, no: it will refuse by itself."""
        try:
            r = await http.get(f"{API}/v3/paths/get/{path}", timeout=1.0, auth=api_auth())
            return r.status_code == 200 and bool(r.json().get("source"))
        except (httpx.HTTPError, ValueError):
            return False

    async def signal(request: Request, method: str, end: str, way: str, session: str | None) -> Response:
        """Pass one WHEP or WHIP request on to MediaMTX. 'session' is None for the first offer."""
        guard_media(request)
        url = target(end, way)
        # One operator at a time. MediaMTX would take a second page's offer and drop it a moment later
        # (overridePublisher: no), and that page would come and go for ever: it is told so here, plainly.
        if session is None and (end, way) == ("operator", "talk") and await taken(SPEAKER):
            raise HTTPException(409, "another page is already talking to the phone")
        # One phone at a time, for the stand-in tab. MediaMTX lets a new sender take phone-mic (the phone that
        # comes back must get its path again, over RTSP): two tabs would take it from each other for ever, and
        # a tab would take it from the phone itself.
        if session is None and (end, way) == ("phone", "talk") and await taken(MIC):
            raise HTTPException(409, "another tab, or the phone, is already sending as the phone")
        if session is not None:
            if not SESSION_ID.match(session):
                raise HTTPException(404, "no such voice session")
            url += f"/{session}"
        passed = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "if-match")}
        try:
            r = await http.request(method, url, content=await request.body(), headers=passed, auth=api_auth())  # every path needs medbot's user
        except httpx.HTTPError as e:  # MediaMTX missing or not up yet
            raise HTTPException(503, f"no sound server: {type(e).__name__}") from None
        headers = {k: r.headers[k] for k in ("content-type", "etag", "accept-patch") if k in r.headers}
        if "location" in r.headers:
            headers["Location"] = f"/voice/{end}/{way}/" + r.headers["location"].rstrip("/").rsplit("/", 1)[-1]
        return Response(r.content, status_code=r.status_code, headers=headers)

    def offline_finds() -> list[dict]:
        """The newest finds the phone sent (phonefind.py), each with its interview's questions and answers."""
        listener = getattr(app.state, "phone_find", None)
        out = []
        for find in listener.finds()[:OFFLINE_SHOWN] if listener is not None else []:
            item = {"id": find["id"], "started": find["started"], "reason": find["reason"], "pictures": len(find["pictures"]),
                    "on_map": find["on_map"] is not None, "no_place": find["no_place"], "qa": [], "unanswered": [], "answers": 0}  # fmt: skip
            name = find.get("interview")
            if isinstance(name, str) and re.fullmatch(r"iv_[0-9A-Za-z_]{1,60}", name):
                try:
                    file = json.loads((interviews_dir / f"{name}.json").read_text(encoding="utf-8"))
                    item["qa"] = [{"question": str(p["question"]), "answer": str(p["answer"])} for p in file.get("qa", [])]
                    item["unanswered"] = [str(q) for q in file.get("unanswered", [])]
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            item["answers"] = sum(1 for p in item["qa"] if p["answer"])
            out.append(item)
        return out

    # The interview without connection (the phone's own, phonefind.py). Before "/voice/{end}/{way}": a path of its own.
    @app.get("/voice/offline")
    async def offline_state(request: Request) -> dict:
        """The switch, the phone's interview state, and the finds it sent (with their words, as the card shows a live interview's)."""
        guard(request)
        pose = phone.tracker.pose if phone is not None else None
        listener = getattr(app.state, "phone_find", None)
        return {"phone": phone is not None, "armed": phone.talk_when_lost if phone is not None else None,
                "state": pose.interview if pose is not None else None, "finds_on": listener is not None,
                "interviews": offline_finds()}  # fmt: skip

    @app.post("/voice/offline")
    async def offline_arm(request: Request) -> dict:
        """{"armed": true|false}: the app talks to the person by itself when its link is lost. Sent in the ack."""
        guard_media(request)
        if phone is None:
            raise HTTPException(404, "not listening for the phone: start medbot with --phone-pose")
        try:
            armed = json.loads(await request.body())["armed"]
        except (ValueError, KeyError, TypeError, RecursionError):  # RecursionError: JSON nested thousands deep
            raise HTTPException(422, 'the body must be {"armed": true} or {"armed": false}') from None
        if not isinstance(armed, bool):
            raise HTTPException(422, '"armed" must be true or false')
        phone.talk_when_lost = armed
        emit("voice.offline_armed", {"armed": armed})
        return await offline_state(request)

    @app.get("/voice")
    async def operator_page() -> RedirectResponse:
        return RedirectResponse("/panel", 307, headers=NO_STORE)  # the voice link is a card on the operator's panel

    @app.get("/voice/phone")
    async def stand_in_page() -> FileResponse:
        return FileResponse(STATIC / "phone.html", headers=NO_STORE)

    @app.post("/voice/operator/take")  # before the route below, which would read "take" as a way
    async def take_the_line(request: Request) -> dict:
        """End the page that talks to the phone now, so that the page that asks can talk instead.

        Only a person's press on the operator's page asks for this. It is the way out when the first
        page died without ending its link: MediaMTX keeps such a session for about half a minute.
        """
        guard_media(request)
        try:
            r = await http.get(f"{API}/v3/paths/get/{SPEAKER}", timeout=1.0, auth=api_auth())
            source = r.json().get("source") if r.status_code == 200 else None
            ended = False
            if isinstance(source, dict) and source.get("type") == "webRTCSession" and isinstance(source.get("id"), str) and SESSION_ID.match(source["id"]):
                ended = (await http.post(f"{API}/v3/webrtcsessions/kick/{source['id']}", timeout=2.0, auth=api_auth())).status_code == 200
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "the sound server is not answering") from None
        return {"ended": ended}

    # --- the interview as text: before the route below, which would read "transcript" as a way ---

    @app.get("/voice/operator/transcript")
    async def transcript(request: Request) -> dict:
        """The interview so far: its turns in the order they were spoken, the one being spoken too ("final": false).
        With it, under "robot", what the robot's own side of the conversation is doing."""
        guard(request)
        transcripts.asked()
        return said()

    @app.post("/voice/operator/transcript")
    async def transcript_on_off(request: Request) -> dict:
        """{"on": true} starts an interview with the operator's link, {"on": false} ends and saves it."""
        guard_media(request)
        if await on_or_off(request):
            await transcripts.start()
        else:
            await robot.stop("interview_ended")  # the robot's conversation is part of the interview
            await transcripts.stop()
        return said()

    @app.post("/voice/operator/handover")
    async def handover(request: Request) -> dict:
        """{"on": true}: the robot talks with the person whenever the medic is silent. {"on": false}: it stops,
        in the middle of its word. Only a person's press on the operator's page asks for this."""
        guard_media(request)
        await (robot.start() if await on_or_off(request) else robot.stop())
        return said()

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
        """What MediaMTX has on the sound paths: is anyone sending, in which format, and how many listen."""
        guard(request)
        if not media_enabled:
            return {"ok": False, "detail": "The station audio link is off in this simulation."}
        out: dict = {"ok": True}
        for name in (MIC, SPEAKER, ROBOT):
            try:
                r = await http.get(f"{API}/v3/paths/get/{name}", timeout=1.0, auth=api_auth())
            except httpx.HTTPError:
                return {"ok": False, "detail": "the sound server is not answering"}
            info = r.json() if r.status_code == 200 else {}
            out[name] = {
                "sending": bool(info.get("ready")),
                "tracks": [str(t) for t in info.get("tracks") or []],
                "listeners": len(info.get("readers") or []),
            }
        return out
