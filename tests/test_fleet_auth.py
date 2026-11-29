"""Exercise the real HTTP/JSON contract with an in-process Verify v2 transport."""

import asyncio
import json
import secrets
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from starlette.requests import HTTPConnection

from medbot.fleet_auth import (
    COOKIE,
    GRANT_SECONDS,
    FleetAuth,
    VonageVerify,
    hash_password,
)


@pytest.fixture(scope="module")
def account():
    password = secrets.token_urlsafe(24)
    return password, hash_password(password)


class VerifyTransport:
    def __init__(self):
        self.checks = {}
        self.latest_code = None
        self.failing = False

    def __call__(self, req):
        assert req.url.host == "api.nexmo.com"
        payload = json.loads(req.content)
        if self.failing:
            return httpx.Response(503, text="retry later")
        if req.url.path == "/v2/verify":
            assert req.headers["Authorization"].startswith("Basic ")
            assert payload["workflow"] == [{"channel": "sms", "to": "12025550126"}]
            assert "code" not in payload
            rid = str(uuid4())
            self.latest_code = f"{secrets.randbelow(1_000_000):06}"
            self.checks[rid] = self.latest_code
            return httpx.Response(202, json={"request_id": rid})
        rid = req.url.path.removeprefix("/v2/verify/")
        if self.checks.get(rid) == payload["code"]:
            self.checks.pop(rid)
            return httpx.Response(200, json={"status": "completed", "request_id": rid})
        return httpx.Response(400, json={"type": "invalid-code"})


async def test_verify_provider_rate_limit_is_reported_for_delivery_and_code_check():
    provider = VonageVerify(
        "test", "test", transport=httpx.MockTransport(lambda _: httpx.Response(429))
    )
    with pytest.raises(HTTPException) as delivery:
        await provider.start("12025550126")
    with pytest.raises(HTTPException) as check:
        await provider.check(str(uuid4()), "123456")
    assert delivery.value.status_code == check.value.status_code == 429


@pytest.fixture
async def service(account):
    provider = VerifyTransport()
    now = [0]
    auth = FleetAuth(
        "medic",
        account[1],
        "+12025550126",
        VonageVerify(
            secrets.token_hex(5),
            secrets.token_urlsafe(18),
            transport=httpx.MockTransport(provider),
        ),
        clock=lambda: now[0],
    )
    app = FastAPI()
    auth.mount(
        app,
        lambda h: (
            h.get("host") == "localhost"
            and h.get("origin") in (None, "http://localhost")
        ),
        {"cerber", "second"}.__contains__,
    )
    async with httpx.AsyncClient(
        base_url="http://localhost", transport=httpx.ASGITransport(app=app)
    ) as client:
        yield client, auth, provider, now


async def sign_in(client, password, provider):
    response = await client.post(
        "/api/auth/login", json={"username": "medic", "password": password}
    )
    assert response.status_code == 200
    cookie = client.cookies.get(COOKIE)
    assert "httponly" in response.headers["set-cookie"].lower()
    assert (await client.get("/api/auth/status")).json()["authenticated"] is False
    response = await client.post(
        "/api/auth/login/verify", json={"code": provider.latest_code}
    )
    assert response.status_code == 200
    assert client.cookies.get(COOKIE) != cookie


def connection(client):
    return HTTPConnection(
        {
            "type": "websocket",
            "headers": [(b"cookie", f"{COOKIE}={client.cookies.get(COOKIE)}".encode())],
        }
    )


async def test_password_login_and_second_factor_are_scoped_separately(service, account):
    client, auth, provider, _ = service
    credentials = {"username": "medic", "password": account[0]}
    bad_payload = await client.post(
        "/api/auth/login", json={**credentials, "username": None}
    )
    assert bad_payload.status_code == 422 and account[0] not in bad_payload.text
    assert (
        await client.post(
            "/api/auth/login",
            json=credentials,
            headers={"origin": "https://other.invalid"},
        )
    ).status_code == 403
    assert (
        await client.post("/api/auth/login", json={**credentials, "password": "wrong"})
    ).status_code == 401
    assert provider.latest_code is None
    assert (await client.post("/api/auth/robots/cerber/challenge")).status_code == 401
    await sign_in(client, account[0], provider)
    conn = connection(client)
    assert auth.authenticated(conn) and not auth.robot_allowed(conn, "cerber")
    assert (await client.post("/api/auth/robots/missing/challenge")).status_code == 404
    assert (await client.post("/api/auth/robots/cerber/challenge")).status_code == 200
    code = {"code": provider.latest_code}
    assert (
        await client.post("/api/auth/robots/second/verify", json=code)
    ).status_code == 403
    assert (await client.post("/api/auth/login/verify", json=code)).status_code == 403
    assert (
        await client.post("/api/auth/robots/cerber/verify", json=code)
    ).status_code == 200
    assert (
        await client.post("/api/auth/robots/cerber/verify", json=code)
    ).status_code == 403
    assert auth.robot_allowed(conn, "cerber") and not auth.robot_allowed(conn, "second")
    ticket = auth.claim_drive(conn, "cerber")
    assert ticket and auth.drive_valid(conn, "cerber", ticket)
    assert auth.claim_drive(conn, "cerber") is None
    auth.release_drive(conn, "cerber", "old-ticket")
    assert auth.drive_valid(conn, "cerber", ticket)
    auth.release_drive(conn, "cerber", ticket)
    assert not auth.drive_valid(conn, "cerber", ticket)
    assert auth.claim_drive(conn, "cerber") is None
    assert auth.authenticated(conn)


async def test_grant_revocation_on_switch_expiry_and_logout(service, account):
    client, auth, provider, now = service
    await sign_in(client, account[0], provider)
    conn = connection(client)

    async def start(robot):
        assert (
            await client.post(f"/api/auth/robots/{robot}/challenge")
        ).status_code == 200

    async def verify(robot):
        assert (
            await client.post(
                f"/api/auth/robots/{robot}/verify", json={"code": provider.latest_code}
            )
        ).status_code == 200

    await start("cerber")
    await verify("cerber")
    ticket = auth.claim_drive(conn, "cerber")
    await start("second")
    assert not auth.drive_valid(conn, "cerber", ticket)
    await verify("second")
    old_grant = auth.robot_grant(conn, "second")
    assert old_grant
    now[0] += GRANT_SECONDS
    assert not auth.robot_allowed(conn, "second")
    await start("second")
    await verify("second")
    assert auth.robot_grant(conn, "second") not in (None, old_grant)
    await client.post("/api/auth/logout")
    assert not auth.authenticated(conn) and not auth.robot_allowed(conn, "second")


async def test_incorrect_codes_and_password_spray_have_limits(service, account):
    client, auth, provider, _ = service
    await sign_in(client, account[0], provider)
    assert (await client.post("/api/auth/robots/cerber/challenge")).status_code == 200
    code = provider.latest_code
    wrong = f"{(int(code) + 1) % 1_000_000:06}"
    for _ in range(3):
        assert (
            await client.post("/api/auth/robots/cerber/verify", json={"code": wrong})
        ).status_code == 403
    assert (
        await client.post("/api/auth/robots/cerber/verify", json={"code": code})
    ).status_code == 403
    assert not auth.robot_allowed(connection(client), "cerber")
    for _ in range(11):
        assert (
            await client.post(
                "/api/auth/login", json={"username": "medic", "password": "wrong"}
            )
        ).status_code == 401
    assert (
        await client.post(
            "/api/auth/login", json={"username": "medic", "password": "wrong"}
        )
    ).status_code == 429


async def test_outage_never_grants_access(service, account):
    client, auth, provider, _ = service
    await sign_in(client, account[0], provider)
    provider.failing = True
    assert (await client.post("/api/auth/robots/cerber/challenge")).status_code == 503
    assert not auth.robot_allowed(connection(client), "cerber")
    provider.failing = False
    assert (await client.post("/api/auth/robots/cerber/challenge")).status_code == 200
    provider.failing = True
    assert (
        await client.post(
            "/api/auth/robots/cerber/verify", json={"code": provider.latest_code}
        )
    ).status_code == 503
    assert not auth.robot_allowed(connection(client), "cerber")


async def test_disconnect_while_provider_checks_code_cannot_restore_access(
    service, account, monkeypatch
):
    client, auth, provider, _ = service
    await sign_in(client, account[0], provider)
    await client.post("/api/auth/robots/cerber/challenge")
    started = asyncio.Event()
    proceed = asyncio.Event()
    check = VonageVerify.check

    async def deferred(self, request_id, code):
        started.set()
        await proceed.wait()
        return await check(self, request_id, code)

    monkeypatch.setattr(VonageVerify, "check", deferred)
    endpoint = "/api/auth/robots/cerber/verify"
    body = {"code": provider.latest_code}
    first = asyncio.create_task(client.post(endpoint, json=body))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        assert (await client.post(endpoint, json=body)).status_code == 409
        assert (
            await client.post("/api/auth/robots/cerber/disconnect")
        ).status_code == 200
    finally:
        proceed.set()
    assert (await first).status_code == 403
    assert not auth.robot_allowed(connection(client), "cerber")


async def test_unconfigured_service_fails_closed():
    app = FastAPI()
    auth = FleetAuth.from_env({})
    auth.mount(app, lambda _: True, lambda _: True)
    async with httpx.AsyncClient(
        base_url="http://localhost", transport=httpx.ASGITransport(app=app)
    ) as client:
        assert not (await client.get("/api/auth/status")).json()["configured"]
        result = await client.post(
            "/api/auth/login", json={"username": "medic", "password": "password"}
        )
        assert result.status_code == 503


async def test_a_missing_provider_is_a_503_also_under_python_O(service, account):
    client, auth, provider, _ = service
    await sign_in(client, account[0], provider)
    real, auth._provider = auth._provider, None
    assert (await client.post("/api/auth/robots/cerber/challenge")).status_code == 503
    auth._provider = real  # no pending code was left behind: the next challenge is not a 409
    assert (await client.post("/api/auth/robots/cerber/challenge")).status_code == 200
    auth._provider = None
    code = {"code": provider.latest_code}
    assert (await client.post("/api/auth/robots/cerber/verify", json=code)).status_code == 503
    auth._provider = real  # the check was let go: the next one is not "already in progress"
    assert (await client.post("/api/auth/robots/cerber/verify", json=code)).status_code == 200
    assert auth.robot_allowed(connection(client), "cerber")
