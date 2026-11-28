"""Teleop wins, through medbot's real server: the routes and the socket the page uses."""

import json
import time

import pytest
from medic_gateway import create_enrolled_app, medic_client

from medbot.lite3 import Lite3Link
from test_drive import HOST, FakeCerber


@pytest.fixture
def cerber():
    c = FakeCerber()
    yield c
    c.sock.close()


def app_for(cerber):
    link = Lite3Link("127.0.0.1", cerber.port, auto_mode=False)
    return create_enrolled_app(link, "rtsp://127.0.0.1:1/none", 8000, deadman_s=30.0, spawn_video=False)  # a long dead-man: it must not be what cancels


def walking_goal(driver) -> list[str]:
    """What nav.follower does: take a token and send one command. Returns the list the cancel reason lands in."""
    why: list[str] = []
    token = driver.engage(why.append)
    assert token is not None and driver.auto_command(token, 0.5, 0.0, 0.0)
    assert driver.auto and driver.moving
    driver.test_token = token
    return why


def gone(driver, cerber) -> None:
    """The goal is dead: its token sends nothing any more."""
    cerber.drain()
    assert not driver.auto
    assert not driver.auto_command(driver.test_token, 0.5, 0.0, 0.0) and not driver.release(driver.test_token)
    assert cerber.drain() == []


ZEROS = [(320, 0.0), (325, 0.0), (321, -0.0)]


def test_the_stop_route_a_command_a_stop_message_and_a_closed_socket_each_cancel_the_goal(cerber):
    app = app_for(cerber)
    with medic_client(app, base_url="http://127.0.0.1:8000", control=True) as client:
        driver = app.state.driver

        why = walking_goal(driver)
        cerber.drain()
        assert client.post("/api/stop").json()["sent"] is True  # the STOP button and Space
        assert why == ["stop"] and not driver.moving and cerber.drain() == ZEROS * 3
        gone(driver, cerber)

        with client.websocket_connect("ws://127.0.0.1:8000/ws/drive", headers=HOST) as ws:
            assert ws.receive_json()["t"] == "hello"

            why = walking_goal(driver)  # a goal runs while the tab is connected: the tab stays the owner
            ws.send_text(json.dumps({"t": "ping"}))  # the page's idle ping must NOT cancel
            time.sleep(0.1)
            assert why == [] and driver.auto
            cerber.drain()
            ws.send_text(json.dumps({"t": "cmd", "vx": 0, "vy": 0, "yaw": 1}))  # a key press
            time.sleep(0.1)
            assert why == ["a command from the driving tab"] and driver.moving
            assert cerber.drain() == [(320, 0.0), (325, 0.0), (321, -1.0)]  # teleop's own command (full stick 1.0 rad/s), no stop in its way
            gone(driver, cerber)
            driver.stop()

            why = walking_goal(driver)
            ws.send_text(json.dumps({"t": "stop"}))  # the last key let go
            time.sleep(0.1)
            assert why == ["stop"] and not driver.moving
            gone(driver, cerber)

            why = walking_goal(driver)
            cerber.drain()
            ws.send_text(json.dumps({"t": "cmd", "vx": "fast", "vy": 0, "yaw": 0}))  # a broken command still takes over
            assert ws.receive_json() == {"t": "rejected", "reason": "invalid"}
            assert why == ["a command from the driving tab"] and not driver.moving and cerber.drain() == ZEROS * 3
            gone(driver, cerber)

            why = walking_goal(driver)
            cerber.drain()
        time.sleep(0.2)  # the tab closed its socket
        assert why == ["the driving tab closed"] and not driver.moving and cerber.drain() == ZEROS * 3
        gone(driver, cerber)

        why = walking_goal(driver)
        cerber.drain()
    # the server shut down
    assert why == ["medbot shuts down"] and not driver.moving
    assert cerber.drain() == ZEROS * 3


def test_a_goal_does_not_start_while_teleop_moves_the_robot(cerber):
    app = app_for(cerber)
    with medic_client(app, base_url="http://127.0.0.1:8000", control=True) as client:
        driver = app.state.driver
        with client.websocket_connect("ws://127.0.0.1:8000/ws/drive", headers=HOST) as ws:
            ws.receive_json()
            ws.send_text(json.dumps({"t": "cmd", "vx": 1, "vy": 0, "yaw": 0}))
            ws.send_text(json.dumps({"t": "ping"}))
            time.sleep(0.1)
            assert driver.moving and driver.engage(lambda why: None) is None
