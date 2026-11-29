"""Single-worker fleet login and per-connection verification using Vonage Verify v2."""

from __future__ import annotations

import asyncio
import getpass
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import HTTPConnection

COOKIE = "medbot_fleet_session"
OTP_SECONDS = 180
SESSION_SECONDS = 3600
GRANT_SECONDS = 900
HASH_FORMAT = re.compile(r"scrypt\$([a-f0-9]{32})\$([a-f0-9]{64})")


def _digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=32768, r=8, p=1, dklen=32, maxmem=64 << 20
    )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${salt.hex()}${_digest(password, salt).hex()}"


def _matches(password: str, encoded: str) -> bool:
    parts = HASH_FORMAT.fullmatch(encoded)
    return bool(
        parts
        and hmac.compare_digest(
            _digest(password, bytes.fromhex(parts[1])), bytes.fromhex(parts[2])
        )
    )


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)


class Code(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    code: str = Field(pattern=r"^[0-9]{6}$", min_length=6, max_length=6)


class _PrivateAuthRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def redacted(request):
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI's default detail echoes rejected inputs, including passwords and OTPs.
                raise HTTPException(422, "Invalid sign-in details.") from None

        return redacted


@dataclass
class Challenge:
    target: str | None  # None means the initial account login.
    expires_at: float
    request_id: str = ""
    attempts: int = 0
    checking: bool = False


@dataclass
class Grant:
    robot_id: str
    expires_at: float
    identifier: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    drive_ticket: str | None = None


@dataclass
class Session:
    expires_at: float
    authenticated: bool = False
    pending: Challenge | None = None
    grant: Grant | None = None
    simulated_grants: dict[str, Grant] = field(default_factory=dict)
    last_verified: str | None = None


class VonageVerify:
    def __init__(
        self,
        key: str,
        secret: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._auth = (key, secret)
        self._transport = transport

    async def _post(self, path: str, body: dict) -> tuple[int, dict]:
        try:
            async with httpx.AsyncClient(
                base_url="https://api.nexmo.com",
                auth=self._auth,
                transport=self._transport,
                timeout=8,
                trust_env=False,
            ) as client:
                response = await client.post(path, json=body)
                if response.status_code == 429:
                    raise HTTPException(429, "Wait before trying verification again.")
                if response.status_code == 401:
                    raise HTTPException(
                        503,
                        "Vonage rejected the API credentials. Check the dashboard API key and its matching API secret.",
                    )
                if response.status_code == 403:
                    raise HTTPException(
                        503,
                        "Verify access was denied by Vonage. Check account permissions and the approved destination on trial accounts.",
                    )
                data = response.json()
                if not isinstance(data, dict):
                    raise TypeError("invalid provider response")
                return response.status_code, data
        except (httpx.HTTPError, TypeError, ValueError):
            raise HTTPException(503, "Verification service unavailable.") from None

    async def start(self, phone: str) -> str:
        status, body = await self._post(
            "/v2/verify",
            {
                "brand": "MedBot",
                "code_length": 6,
                "workflow": [{"channel": "sms", "to": phone}],
            },
        )
        if status == 409:
            raise HTTPException(409, "An SMS verification is already in progress.")
        if status == 202:
            try:
                return str(UUID(str(body.get("request_id", ""))))
            except ValueError:
                pass
        raise HTTPException(503, "Unable to deliver a verification code.")

    async def check(self, request_id: str, code: str) -> bool:
        status, body = await self._post(f"/v2/verify/{request_id}", {"code": code})
        if status == 200:
            return (
                body.get("status") == "completed"
                and body.get("request_id") == request_id
            )
        if status in (400, 404, 409, 410, 422):
            return False
        raise HTTPException(503, "Unable to verify the code.")


class FleetAuth:
    """A single enrolled demo account. Session state is private to this server process."""

    def __init__(
        self,
        username: str,
        password_hash: str,
        phone: str,
        provider: VonageVerify | None,
        *,
        clock: Callable[[], float] = time.monotonic,
        cookie_name: str = COOKIE,
    ):
        self.cookie_name = cookie_name
        self.username = username
        self._password_hash = password_hash
        self._phone = phone.removeprefix("+")
        self._provider = provider
        self._clock = clock
        self.configured = bool(
            username
            and HASH_FORMAT.fullmatch(password_hash)
            and re.fullmatch(r"[1-9][0-9]{6,14}", self._phone)
            and provider
        )
        self._sessions: dict[str, Session] = {}
        self._login_attempts: deque[float] = deque()
        self._sms_attempts: deque[float] = deque()

    def _require_provider(self) -> VonageVerify:
        """The verification provider. A real check, not an assert: it holds under python -O too."""
        if self._provider is None:
            raise HTTPException(503, "Verification service unavailable.")
        return self._provider

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> FleetAuth:
        e = os.environ if env is None else env
        key, secret = e.get("VONAGE_API_KEY", ""), e.get("VONAGE_API_SECRET", "")
        return cls(
            e.get("MEDBOT_MEDIC_USERNAME", ""),
            e.get("MEDBOT_MEDIC_PASSWORD_HASH", ""),
            e.get("MEDBOT_MEDIC_PHONE", ""),
            VonageVerify(key, secret) if key and secret else None,
        )

    def _limit(self, window: deque[float], maximum: int, seconds: float) -> None:
        now = self._clock()
        while window and window[0] <= now - seconds:
            window.popleft()
        if len(window) >= maximum:
            raise HTTPException(429, "Too many attempts. Try again later.")
        window.append(now)

    def _session(self, conn: HTTPConnection) -> Session | None:
        token = conn.cookies.get(self.cookie_name, "")
        session = self._sessions.get(token)
        if session and session.expires_at <= self._clock():
            del self._sessions[token]
            return None
        return session

    def authenticated(self, conn: HTTPConnection) -> bool:
        session = self._session(conn)
        return bool(session and session.authenticated)

    def _grant(self, conn: HTTPConnection, robot_id: str) -> Grant | None:
        session = self._session(conn)
        if not session or not session.authenticated:
            return None
        grant = session.simulated_grants.get(robot_id) or session.grant
        if grant and grant.robot_id == robot_id and grant.expires_at > self._clock():
            return grant
        return None

    def robot_allowed(self, conn: HTTPConnection, robot_id: str) -> bool:
        return self._grant(conn, robot_id) is not None

    def robot_grant(self, conn: HTTPConnection, robot_id: str) -> str | None:
        """Capture the server-side identifier to recheck after awaits or during a stream."""
        grant = self._grant(conn, robot_id)
        return grant.identifier if grant is not None else None

    def claim_drive(self, conn: HTTPConnection, robot_id: str) -> str | None:
        grant = self._grant(conn, robot_id)
        if grant is None or grant.drive_ticket is not None:
            return None
        grant.drive_ticket = secrets.token_urlsafe(24)
        return grant.drive_ticket

    def drive_valid(self, conn: HTTPConnection, robot_id: str, ticket: str) -> bool:
        grant = self._grant(conn, robot_id)
        return bool(ticket and grant and grant.drive_ticket == ticket)

    def release_drive(self, conn: HTTPConnection, robot_id: str, ticket: str) -> None:
        if self.drive_valid(conn, robot_id, ticket):
            session = self._session(conn)
            if session is None:  # drive_valid found a grant, so a session: never None, also under python -O
                raise RuntimeError("release_drive: a valid drive ticket with no session")
            if robot_id in session.simulated_grants:
                session.simulated_grants[robot_id].drive_ticket = None
            else:
                session.grant = None

    def _save_session(
        self, request: Request, response: Response, session: Session
    ) -> None:
        old = request.cookies.get(self.cookie_name, "")
        self._sessions.pop(old, None)
        token = secrets.token_urlsafe(32)
        self._sessions[token] = session
        local_http = request.url.scheme == "http" and request.url.hostname in (
            "localhost",
            "127.0.0.1",
            "::1",
        )
        response.set_cookie(
            self.cookie_name,
            token,
            httponly=True,
            secure=not local_http,
            samesite="strict",
            max_age=max(1, int(session.expires_at - self._clock())),
        )

    async def _start(self, session: Session, target: str | None) -> None:
        now = self._clock()
        for token, other in list(self._sessions.items()):
            if other.expires_at <= now:
                del self._sessions[token]
        if any(
            s.pending and s.pending.expires_at > now for s in self._sessions.values()
        ):
            raise HTTPException(
                409, "Finish the pending verification or wait for it to expire."
            )
        provider = self._require_provider()  # before the session changes: a missing provider leaves no pending code
        self._limit(self._sms_attempts, 20, 3600)
        pending = Challenge(target=target, expires_at=now + OTP_SECONDS)
        session.pending = pending
        session.grant = None
        try:
            pending.request_id = await provider.start(self._phone)
        except BaseException:
            if session.pending is pending:
                session.pending = None
            raise

    async def _check(
        self, request: Request, session: Session, target: str | None, code: str
    ) -> None:
        pending = session.pending
        if (
            not pending
            or pending.target != target
            or not pending.request_id
            or pending.expires_at <= self._clock()
        ):
            raise HTTPException(403, "No active verification for this action.")
        if pending.checking:
            raise HTTPException(409, "Code check already in progress.")
        pending.checking = True
        pending.attempts += 1
        try:
            valid = await self._require_provider().check(pending.request_id, code)
            if (
                not valid
                or session.pending is not pending
                or self._session(request) is not session
                or pending.expires_at <= self._clock()
            ):
                raise HTTPException(403, "Code incorrect or expired.")
            session.pending = None
        finally:
            pending.checking = False
            if pending.attempts >= 3 and session.pending is pending:
                session.pending = None

    def mount(
        self,
        app: FastAPI,
        trusted: Callable,
        robot_exists: Callable[[str], bool],
        *,
        simulated: Callable[[str], bool] = lambda _: False,
    ) -> None:
        async def protect(request: Request, response: Response) -> None:
            if not trusted(request.headers):
                raise HTTPException(403, "Wrong host or origin.")
            response.headers["Cache-Control"] = "no-store"

        router = APIRouter(
            prefix="/api/auth",
            dependencies=[Depends(protect)],
            route_class=_PrivateAuthRoute,
        )

        def require_session(request: Request, *, full: bool) -> Session:
            session = self._session(request)
            if not session or (full and not session.authenticated):
                raise HTTPException(401, "Sign in first.")
            return session

        @router.get("/status")
        async def status(request: Request):
            session = self._session(request)
            active = bool(session and session.authenticated)
            grant = session.grant if active else None
            retained = list(session.simulated_grants) if active else []
            ids = retained.copy()
            if grant and grant.expires_at > self._clock():
                ids.append(grant.robot_id)
            pending = session.pending if session else None
            return {
                "configured": self.configured,
                "authenticated": active,
                "login_pending": bool(
                    pending
                    and pending.target is None
                    and pending.expires_at > self._clock()
                ),
                "pending_robot_id": pending.target
                if pending and pending.expires_at > self._clock()
                else None,
                "username": self.username if active else None,
                "robot_id": session.last_verified
                if active and session.last_verified in ids
                else next(iter(reversed(ids)), None),
                "robot_ids": ids,
                "remembered_robot_ids": retained,
            }

        @router.post("/login")
        async def login(credentials: Login, request: Request, response: Response):
            if not self.configured:
                raise HTTPException(
                    503, "Configure the enrolled medic and Vonage Verify credentials."
                )
            self._limit(self._login_attempts, 12, 300)
            matches = await asyncio.to_thread(
                _matches, credentials.password, self._password_hash
            )
            if not (matches and credentials.username == self.username):
                raise HTTPException(401, "Incorrect username or password.")
            if self.authenticated(request):
                raise HTTPException(409, "Already signed in.")
            session = Session(expires_at=self._clock() + OTP_SECONDS)
            # Register before awaiting the SMS so competing requests cannot send a second challenge.
            provisional = secrets.token_urlsafe(32)
            self._sessions[provisional] = session
            try:
                await self._start(session, None)
                self._save_session(request, response, session)
            finally:
                self._sessions.pop(provisional, None)
            return {"status": "code_sent"}

        @router.post("/login/verify")
        async def verify_login(data: Code, request: Request, response: Response):
            session = require_session(request, full=False)
            await self._check(request, session, None, data.code)
            session.authenticated = True
            session.expires_at = self._clock() + SESSION_SECONDS
            self._save_session(request, response, session)
            return {"status": "authenticated"}

        @router.post("/robots/{robot_id}/challenge")
        async def connect(robot_id: str, request: Request):
            session = require_session(request, full=True)
            if not robot_exists(robot_id):
                raise HTTPException(404, "Unknown robot.")
            await self._start(session, robot_id)
            return {"status": "code_sent"}

        @router.post("/robots/{robot_id}/verify")
        async def verify_robot(robot_id: str, data: Code, request: Request):
            session = require_session(request, full=True)
            if not robot_exists(robot_id):
                raise HTTPException(404, "Unknown robot.")
            await self._check(request, session, robot_id, data.code)
            if simulated(robot_id):
                session.simulated_grants[robot_id] = Grant(robot_id, session.expires_at)
            else:
                session.grant = Grant(robot_id, self._clock() + GRANT_SECONDS)
            session.last_verified = robot_id
            return {"status": "connected", "robot_id": robot_id}

        @router.post("/robots/{robot_id}/disconnect")
        async def disconnect(robot_id: str, request: Request):
            session = require_session(request, full=True)
            session.simulated_grants.pop(robot_id, None)
            if session.grant and session.grant.robot_id == robot_id:
                session.grant = None
            if session.pending and session.pending.target == robot_id:
                session.pending = None
            return {"status": "disconnected"}

        @router.post("/logout")
        async def logout(request: Request, response: Response):
            self._sessions.pop(request.cookies.get(self.cookie_name, ""), None)
            response.delete_cookie(self.cookie_name, httponly=True, samesite="strict")
            return {"status": "logged_out"}

        app.include_router(router)


if __name__ == "__main__":
    password = getpass.getpass("New medic password: ")
    if len(password) < 12 or password != getpass.getpass("Confirm password: "):
        raise SystemExit(
            "Use at least 12 characters and enter the same password twice."
        )
    print(hash_password(password))
