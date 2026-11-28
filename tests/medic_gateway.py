"""Test gateways with a private SMS inbox and the real operator sign-in flow."""

import secrets
from contextlib import contextmanager
from functools import cache
from uuid import uuid4

from fastapi.testclient import TestClient

from medbot.fleet_auth import FleetAuth, hash_password


class MedicAccount:
    def __init__(self, password, password_hash):
        self.password = password
        self.inbox = {}
        self.latest = None
        self.auth = FleetAuth("medic", password_hash, "12025550145", self)

    async def start(self, phone):
        assert phone == "12025550145"
        request_id = str(uuid4())
        self.latest = f"{secrets.randbelow(1000000):06}"
        self.inbox[request_id] = self.latest
        return request_id

    async def check(self, request_id, code):
        if self.inbox.get(request_id) != code:
            return False
        del self.inbox[request_id]
        return True

    def login(self, client):
        data = {"username": "medic", "password": self.password}
        assert client.post("/api/auth/login", json=data).status_code == 200
        assert client.post("/api/auth/login/verify", json={"code": self.latest}).status_code == 200

    def connect(self, client, robot):
        path = f"/api/auth/robots/{robot}"
        assert client.post(path + "/challenge").status_code == 200
        assert client.post(path + "/verify", json={"code": self.latest}).status_code == 200


@cache
def credentials():
    password = secrets.token_urlsafe(24)
    return password, hash_password(password)


def create_enrolled_app(*args, **kwargs):
    from medbot.app import create_app

    account = MedicAccount(*credentials())
    app = create_app(*args, auth=account.auth, **kwargs)
    app.state.test_medic = account
    return app


@contextmanager
def medic_client(app, *, base_url, control=False):
    with TestClient(app, base_url=base_url) as client:
        app.state.test_medic.login(client)
        if control:
            app.state.test_medic.connect(client, "cerber")
        yield client
