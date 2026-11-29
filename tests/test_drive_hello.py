"""A drive socket that fails before its first message does not keep the robot taken (Aikido 1241658533)."""

from fastapi.testclient import TestClient
from starlette.websockets import WebSocket

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link

HOST = {"host": "127.0.0.1:8000"}


def test_a_failed_hello_lets_the_next_tab_drive(monkeypatch):
    link = Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False, insecure=True)
    app = create_app(link, "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    real_send = WebSocket.send_json
    failed = []

    async def send_json(self, data, *args, **kwargs):
        if data.get("t") == "hello" and not failed:
            failed.append(self)
            raise ConnectionResetError("the peer went away during the hello")
        return await real_send(self, data, *args, **kwargs)

    monkeypatch.setattr(WebSocket, "send_json", send_json)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        try:
            with client.websocket_connect("/ws/drive", headers=HOST) as ws:
                ws.receive_json()
        except Exception:
            pass  # the first tab's hello failed: its socket is gone
        assert failed
        assert app.state.driver.owner is None  # before the fix the dead socket stayed the owner
        with client.websocket_connect("/ws/drive", headers=HOST) as ws:
            assert ws.receive_json()["t"] == "hello"  # before the fix: closed with 4409
