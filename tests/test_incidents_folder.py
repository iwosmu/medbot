"""The data folder: one medbot writes there at a time, and each map has a mission of its own (incidents/folder.py)."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from medic_gateway import create_enrolled_app, medic_client

from medbot import __main__ as cli
from medbot.incidents.folder import LOCK, NO_MAP, Hold, InUse, adopt_old, mission_name
from medbot.incidents.store import FILE, Store
from medbot.lite3 import FullStick, Lite3Link

from test_twin_proof import house, write_map

ROOT = Path(__file__).parent.parent
BASE = "http://127.0.0.1:8000"


def app(data_dir, map_file=None):
    link = Lite3Link("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=False)  # the discard port: nothing is sent anyway
    return create_enrolled_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, data_dir=data_dir, map_file=map_file)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def medbot(data_dir: Path, port: int) -> subprocess.Popen:
    """A real medbot on this laptop only: the robot is 127.0.0.1, and nothing is sent until somebody drives."""
    cmd = [sys.executable, "-m", "medbot", "--host", "127.0.0.1", "--no-auto-mode", "--no-video", "--port", str(port), "--data-dir", str(data_dir)]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT)


def serving(port: int, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while True:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/login", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        assert time.monotonic() < end, "medbot did not start"
        time.sleep(0.1)


# --- one writer ----------------------------------------------------------------------------------


def test_a_folder_is_held_by_one_and_freed_when_let_go(tmp_path):
    first, second = Hold(tmp_path / "data"), Hold(tmp_path / "data")
    first.take()
    first.take()  # holding it twice is holding it
    with pytest.raises(InUse) as e:
        second.take()
    said = str(e.value)
    assert str(tmp_path / "data") in said and "--data-dir" in said and f"(process {os.getpid()})" in said and "\n" not in said
    assert (tmp_path / "data" / LOCK).read_text() == f"{os.getpid()}\n"  # the one refused did not empty it
    first.release()
    second.take()  # the file is still there: it is the lock on it that counts, not the file
    second.release()
    second.release()


def test_a_second_app_on_a_folder_in_use_is_not_made(tmp_path):
    with medic_client(app(tmp_path), base_url=BASE, control=True) as client:
        assert client.post("/api/incidents", json={"type": "fire", "x": 1, "y": 2}).status_code == 201
        with pytest.raises(InUse, match="--data-dir"):
            app(tmp_path)
        other = app(tmp_path / "other")  # a folder of its own is fine
        other.state.data_folder.release()
    # The first one has stopped: the folder is free, and what it wrote is there.
    with medic_client(app(tmp_path), base_url=BASE, control=True) as client:
        assert [i["name"] for i in client.get("/api/incidents").json()["incidents"]] == ["Fire 1"]
        assert [e["seq"] for e in client.get("/api/events").json()["events"]] == [1, 2, 3]


def test_a_second_medbot_on_the_folder_stops_with_one_plain_line_and_a_crash_frees_it(tmp_path):
    """Two medbots on one folder each counted seq on their own: the real log had 19, 73, 74, 75 and 114 twice."""
    data = tmp_path / "data"
    first_port, third_port = free_port(), free_port()
    first = medbot(data, first_port)
    third = None
    try:
        serving(first_port)
        second = medbot(data, free_port())
        out, err = second.communicate(timeout=20)
        last = err.splitlines()[-1]
        assert second.returncode == 2 and "Traceback" not in err and ": error: " in last, err
        assert f"the data folder {data} is in use by another medbot (process {first.pid})" in last and "--data-dir" in last
        assert "page http://" not in out  # it never said it serves

        # kill -9: the first one cannot tidy up. The system frees the folder, so the next medbot starts.
        first.send_signal(signal.SIGKILL)
        first.wait(timeout=10)
        assert (data / LOCK).is_file()  # left behind, and it means nothing
        third = medbot(data, third_port)
        serving(third_port)
        events = [json.loads(line) for line in (data / NO_MAP / FILE).read_text().splitlines()]
        assert [(e["seq"], e["kind"]) for e in events] == [(1, "mission.started"), (2, "mission.started")]  # no number twice
    finally:
        for process in (first, third):
            if process is not None:
                process.kill()
                process.communicate()


# --- a mission for each map ------------------------------------------------------------------------


def test_each_map_has_its_own_mission(tmp_path):
    data = tmp_path / "data"
    ward, yard = write_map(tmp_path, house(), "ward"), write_map(tmp_path, house(), "yard")
    with medic_client(app(data, ward), base_url=BASE, control=True) as client:
        assert client.post("/api/incidents", json={"type": "fire", "x": 1, "y": 2}).status_code == 201
    # Another place's map: none of the first one's tags, and a log that starts at 1.
    with medic_client(app(data, yard), base_url=BASE, control=True) as client:
        assert client.get("/api/incidents").json()["incidents"] == []
        assert [(e["seq"], e["kind"], e["data"]["map"]) for e in client.get("/api/events").json()["events"]] == [(1, "mission.started", "yard")]
        assert client.post("/api/incidents", json={"type": "hazard", "x": 0, "y": 0}).status_code == 201
    # No map: a mission of its own too.
    with medic_client(app(data), base_url=BASE, control=True) as client:
        assert client.get("/api/incidents").json()["incidents"] == []
    # The first map again: its tag, and only its own.
    with medic_client(app(data, ward), base_url=BASE, control=True) as client:
        assert [i["name"] for i in client.get("/api/incidents").json()["incidents"]] == ["Fire 1"]
    assert sorted(p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file()) == [f"{NO_MAP}/{FILE}", LOCK, f"ward/{FILE}", f"yard/{FILE}"]


@pytest.mark.parametrize(
    "name, folder",
    [
        ("space", "space"), ("space-cut-0.08-0.60", "space-cut-0.08-0.60"), ("sala ćwiczeń 2", "sala-ćwiczeń-2"), ("a/b\\c", "a-b-c"),
        ("..", "map.."), (".hidden", "map.hidden"), (NO_MAP, "map" + NO_MAP), ("", "map"), ("///", "-"),
    ],
)  # fmt: skip
def test_a_maps_name_as_a_folder(name, folder):
    assert mission_name(name) == folder and "/" not in folder and folder not in (".", "..") and folder != NO_MAP
    assert mission_name(None) == NO_MAP


# --- the file of the layout until now ----------------------------------------------------------------


def old_log(*maps) -> str:
    """A log as medbot wrote it into the top of the data folder: a start for each of `maps`, and one tag."""
    starts = [{"seq": n, "ts": "2026-11-28T14:00:00Z", "kind": "mission.started", "data": {"map": m, "incidents": 0}} for n, m in enumerate(maps, 1)]
    tag = {"id": "k3f9", "type": "fire", "name": "Fire 1", "note": "", "x": 1.0, "y": 2.0, "z": 0.0, "status": "open", "outcome": "", "created_at": "2026-11-28T14:00:01Z", "updated_at": "2026-11-28T14:00:01Z"}
    events = starts + [{"seq": len(maps) + 1, "ts": tag["created_at"], "kind": "incident.created", "data": tag}]
    return "".join(json.dumps(e) + "\n" for e in events) + "a line that is not an event\n"


def test_the_old_file_moves_to_the_map_it_names(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    # As the real one: starts with and without a map, the last of them without (a test run).
    written = old_log(None, "room", None, "room", None)
    (data / FILE).write_text(written)
    with medic_client(app(data, write_map(tmp_path, house())), base_url=BASE, control=True) as client:  # the map is "room"
        assert [i["name"] for i in client.get("/api/incidents").json()["incidents"]] == ["Fire 1"]
        assert client.get("/api/events").json()["last"] == 7  # its six lines, and this start
    assert not (data / FILE).exists()
    assert (data / "room" / FILE).read_text().startswith(written)  # moved whole, not a byte changed


def test_the_old_file_is_filed_by_what_it_says_not_by_who_starts(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    written = old_log("ward")
    (data / FILE).write_text(written)
    with medic_client(app(data), base_url=BASE, control=True) as client:  # a medbot with no map finds it
        assert client.get("/api/incidents").json()["incidents"] == []
    assert not (data / FILE).exists() and (data / "ward" / FILE).read_text() == written
    assert Store(data / "ward").list_incidents()[0]["name"] == "Fire 1"


def test_an_old_file_that_names_no_map_is_the_mission_of_no_map(tmp_path):
    (tmp_path / FILE).write_text(old_log(None, None))
    said = adopt_old(tmp_path)
    assert said == f"{tmp_path / FILE}: a mission log of the old layout, moved to {tmp_path / NO_MAP / FILE}"
    assert (tmp_path / NO_MAP / FILE).read_text() == old_log(None, None)
    assert adopt_old(tmp_path) is None  # nothing left to move


def test_the_old_file_is_never_put_over_another_log(tmp_path):
    (tmp_path / "room").mkdir()
    (tmp_path / "room" / FILE).write_text("the log that is there\n")
    (tmp_path / FILE).write_text(old_log("room"))
    said = adopt_old(tmp_path)
    assert "left as it is" in said and str(tmp_path / "room" / FILE) in said
    assert (tmp_path / FILE).read_text() == old_log("room") and (tmp_path / "room" / FILE).read_text() == "the log that is there\n"


# --- the default folder ------------------------------------------------------------------------------


def test_medbot_with_no_data_dir_in_a_test_does_not_use_the_real_folder(monkeypatch):
    """tests/conftest.py: the default is a scratch folder for the whole run, also in a process a test starts."""
    served = []
    monkeypatch.setattr(sys, "argv", ["medbot", "--host", "127.0.0.1", "--no-video"])
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.append(app))
    cli.main()
    data_dir = served[0].state.panel.data_dir
    served[0].state.data_folder.release()
    assert data_dir == Path(os.environ["MEDBOT_DATA_DIR"]) and Path.home() / "medbot-data" not in (data_dir, *data_dir.parents)
    # Outside the tests the default is the real one.
    monkeypatch.delenv("MEDBOT_DATA_DIR")
    monkeypatch.setattr(sys, "argv", ["medbot", "--help"])
    with pytest.raises(SystemExit):
        cli.main()
