"""The mission log's store: the JSONL file, the incidents its events add up to, a restart, a broken line, threads."""

import json
import threading

import pytest

from medbot.incidents.store import FILE, Store, Taken


class Clock:
    """A clock for the store: one second later at each look, so the order of the times can be checked."""

    def __init__(self) -> None:
        self.s = 0

    def __call__(self) -> str:
        self.s += 1
        return f"2026-11-28T15:{self.s // 60:02d}:{self.s % 60:02d}Z"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "missions", now=Clock())


def lines(store) -> list[dict]:
    return [json.loads(line) for line in store.path.read_text().splitlines()]


def test_create_list_update_delete(store):
    assert store.list_incidents() == [] and store.events_after(0) == ([], 0)
    assert store.path.parent.is_dir()  # the store makes the data folder
    fire = store.create("fire", 3.2, -1.5)
    assert fire == {
        "id": fire["id"], "type": "fire", "name": "Fire 1", "note": "", "x": 3.2, "y": -1.5, "z": 0.0,
        "status": "open", "outcome": "", "created_at": "2026-11-28T15:00:01Z", "updated_at": "2026-11-28T15:00:01Z",
    }  # fmt: skip
    assert len(fire["id"]) == 4 and fire["id"].isalnum()
    person = store.create("casualty", 1, 2, z=0.4, name="Man by the door", note="awake")
    assert (person["name"], person["note"], person["z"]) == ("Man by the door", "awake", 0.4)
    assert store.list_incidents() == [fire, person]

    changed = store.update(fire["id"], {"status": "confirmed", "note": "kitchen"})
    assert changed == fire | {"status": "confirmed", "note": "kitchen", "updated_at": "2026-11-28T15:00:03Z"}
    assert store.list_incidents() == [changed, person]
    assert store.update("nope", {"status": "resolved"}) is None

    assert store.delete(fire["id"]) is True and store.delete(fire["id"]) is False
    assert store.list_incidents() == [person]
    # What the store hands out is a copy: changing it changes nothing inside.
    store.list_incidents()[0]["name"] = "x"
    person["name"] = "y"
    assert store.list_incidents()[0]["name"] == "Man by the door"


def test_names_count_up_for_each_type(store):
    assert [store.create("fire", 0, 0)["name"] for _ in range(2)] == ["Fire 1", "Fire 2"]
    assert store.create("casualty", 0, 0)["name"] == "Injured person 1"
    assert store.create("fire", 0, 0, name="Kitchen")["name"] == "Kitchen"  # a name of the operator's takes no number
    third = store.create("fire", 0, 0)
    assert third["name"] == "Fire 3"
    # A number is not given twice: the log still says "Fire 3" about the deleted one.
    store.delete(third["id"])
    assert store.create("fire", 0, 0)["name"] == "Fire 4"
    # The operator's own "Hazard 7" counts too.
    store.create("hazard", 0, 0, name="Hazard 7")
    assert store.create("hazard", 0, 0)["name"] == "Hazard 8"
    assert [store.create(t, 0, 0)["name"] for t in ("blocked", "note")] == ["Blocked path 1", "Note 1"]


def test_a_second_access_point_moves_the_first(store):
    assert store.access_point() is None
    first = store.create("access_point", 1.0, 2.0, z=1.8)
    assert first["name"] == "Access point 1" and store.access_point() == (1.0, 2.0)
    second = store.create("access_point", -4.0, 0.5)
    assert second["id"] == first["id"] and (second["x"], second["y"], second["z"]) == (-4.0, 0.5, 1.8)  # no z given: it keeps its height
    assert [i["type"] for i in store.list_incidents()] == ["access_point"] and store.access_point() == (-4.0, 0.5)
    events, _ = store.events_after(0)
    assert [e["kind"] for e in events] == ["incident.created", "incident.updated"]
    assert events[1]["data"]["changed"] == {"x": -4.0, "y": 0.5} and events[1]["data"]["was"] == {"x": 1.0, "y": 2.0}
    # A name given with the second one goes to the first.
    assert store.create("access_point", -4.0, 0.5, name="Router")["name"] == "Router"
    # Another incident cannot become a second access point either.
    fire = store.create("fire", 0, 0)
    with pytest.raises(Taken, match="already an access point"):
        store.update(fire["id"], {"type": "access_point"})
    assert store.list_incidents()[1] == fire
    # With the first one gone there is none, and a new one is made.
    store.delete(first["id"])
    assert store.access_point() is None
    assert store.create("access_point", 9, 9)["id"] != first["id"] and store.access_point() == (9.0, 9.0)


def test_the_blocked_paths_in_force_are_those_open_or_confirmed(store, tmp_path):
    """What the twin's planner keeps away from: a Blocked path tag, until it is resolved or was a false alarm."""
    assert store.blocked() == []
    one, two = store.create("blocked", 1.0, 2.0), store.create("blocked", -3.5, 0.25)
    store.create("fire", 9, 9)  # no other type blocks
    assert sorted(store.blocked()) == [(-3.5, 0.25), (1.0, 2.0)]
    for status, in_force in (("confirmed", True), ("resolved", False), ("open", True), ("false_alarm", False)):
        store.update(one["id"], {"status": status})
        assert ((1.0, 2.0) in store.blocked()) == in_force, status
    store.update(two["id"], {"x": 4.0, "y": 4.0})
    assert store.blocked() == [(4.0, 4.0)]
    store.update(two["id"], {"type": "hazard"})
    assert store.blocked() == []
    store.update(one["id"], {"status": "open"})
    assert Store(tmp_path / "missions").blocked() == [(1.0, 2.0)]  # after a restart: the same
    store.delete(one["id"])
    assert store.blocked() == []


def test_the_events_have_rising_seq_and_say_what_changed(store):
    fire = store.create("fire", 3.2, -1.5)
    store.update(fire["id"], {"status": "confirmed", "x": 3.0})
    store.update(fire["id"], {"status": "confirmed", "x": 3.0})  # nothing changed: no event
    store.update(fire["id"], {"name": "Kitchen fire", "id": "zzzz", "created_at": "never"})  # only the fields of an incident
    store.append_event("twin.goto", {"x": 1.0, "y": 2.0, "snapped": False})
    store.delete(fire["id"])
    events, last = store.events_after(0)
    assert [e["seq"] for e in events] == [1, 2, 3, 4, 5] and last == 5
    assert [e["ts"] for e in events] == sorted(e["ts"] for e in events)
    assert [e["kind"] for e in events] == ["incident.created", "incident.updated", "incident.updated", "twin.goto", "incident.deleted"]
    assert all(set(e) == {"seq", "ts", "kind", "data"} for e in events)
    assert events[0]["data"] == fire
    assert events[1]["data"] == {"id": fire["id"], "type": "fire", "name": "Fire 1", "changed": {"status": "confirmed", "x": 3.0}, "was": {"status": "open", "x": 3.2}}
    assert events[2]["data"] == {"id": fire["id"], "type": "fire", "name": "Kitchen fire", "changed": {"name": "Kitchen fire"}, "was": {"name": "Fire 1"}}
    assert events[3]["data"] == {"x": 1.0, "y": 2.0, "snapped": False}
    # The deleted one is in its event as it was at the end.
    assert events[4]["data"] == fire | {"status": "confirmed", "x": 3.0, "name": "Kitchen fire", "updated_at": events[2]["ts"]}
    # The file is these events, one for each line, and nothing else.
    assert lines(store) == events


def test_a_name_we_gave_follows_the_type(store):
    fire = store.create("fire", 0, 0)
    hazard = store.update(fire["id"], {"type": "hazard"})
    assert (hazard["type"], hazard["name"]) == ("hazard", "Hazard 1")
    assert store.events_after(1)[0][0]["data"]["changed"] == {"type": "hazard", "name": "Hazard 1"}
    # The operator's own name stays, also one sent with the change.
    kitchen = store.create("fire", 0, 0, name="Kitchen")
    assert store.update(kitchen["id"], {"type": "note"})["name"] == "Kitchen"
    again = store.create("fire", 0, 0)
    assert store.update(again["id"], {"type": "blocked", "name": again["name"]})["name"] == "Fire 2"


def test_events_after_and_its_limit(store):
    for i in range(7):
        store.append_event("twin.goto", {"i": i})
    assert [e["seq"] for e in store.events_after(0)[0]] == [1, 2, 3, 4, 5, 6, 7]
    events, last = store.events_after(2, 3)  # the oldest three after 2, and the last seq of the whole log
    assert [e["seq"] for e in events] == [3, 4, 5] and last == 7
    assert store.events_after(5, 200) == (store.events_after(0)[0][5:], 7)
    assert store.events_after(7, 200) == ([], 7) and store.events_after(99)[0] == []
    assert store.events_after(-1, 2)[0] == store.events_after(0)[0][:2]


def test_a_restart_keeps_everything(tmp_path):
    clock = Clock()
    first = Store(tmp_path, now=clock)
    fire = first.create("fire", 3.2, -1.5)
    gone = first.create("fire", 0, 0)
    ap = first.create("access_point", 1, 1)
    first.update(fire["id"], {"status": "resolved", "outcome": "put out", "note": "żar w kuchni"})
    first.create("access_point", 2, 2)
    first.delete(gone["id"])
    first.append_event("twin.arrived", {"x": 1.0})
    before = first.list_incidents(), first.events_after(0)

    again = Store(tmp_path, now=clock)  # a new store on the same folder: the server started again
    assert (again.list_incidents(), again.events_after(0)) == before and again.skipped == 0
    assert [i["id"] for i in again.list_incidents()] == [fire["id"], ap["id"]]
    assert again.list_incidents()[0]["note"] == "żar w kuchni" and again.access_point() == (2.0, 2.0)
    # It goes on where the first one stopped: the next seq, the next number, no id twice.
    assert again.append_event("mission.started", {})["seq"] == before[1][1] + 1
    new = again.create("fire", 0, 0)
    assert new["name"] == "Fire 3" and new["id"] not in (fire["id"], gone["id"], ap["id"])
    assert again.create("access_point", 3, 3)["id"] == ap["id"]
    # And a third one reads what both wrote.
    assert Store(tmp_path).list_incidents() == again.list_incidents()


def test_a_broken_last_line_is_skipped(tmp_path):
    first = Store(tmp_path, now=Clock())
    fire = first.create("fire", 1, 2)
    first.update(fire["id"], {"status": "confirmed"})
    whole = first.path.read_text()
    # The laptop died in the middle of the third event: half a line, with no end.
    first.path.write_text(whole + '{"seq":3,"ts":"2026-11-28T15:00:03Z","kind":"incident.upd')

    again = Store(tmp_path, now=Clock())
    assert again.skipped == 1
    assert again.list_incidents() == first.list_incidents() and again.events_after(0) == first.events_after(0)
    # The next event starts on a line of its own: it does not join the broken one and get lost with it.
    assert again.append_event("mission.started", {})["seq"] == 3
    again.update(fire["id"], {"status": "resolved"})
    third = Store(tmp_path)
    assert third.skipped == 1 and third.list_incidents()[0]["status"] == "resolved"
    assert [e["seq"] for e in third.events_after(0)[0]] == [1, 2, 3, 4]
    assert first.path.read_text().endswith("\n") and len(first.path.read_text().splitlines()) == 5  # nothing was rewritten


def test_lines_that_are_not_events_are_skipped_wherever_they_are(tmp_path):
    first = Store(tmp_path, now=Clock())
    fire = first.create("fire", 1, 2)
    good = first.path.read_text()
    rubbish = ["not json at all", "[1, 2, 3]", '{"seq": "one", "ts": "x", "kind": "k", "data": {}}', '{"seq": 7, "ts": "x", "kind": "k"}', "", "\x00\xff\xfe".encode("latin-1").decode("latin-1")]
    # Events that do not fit an incident are kept in the log and change nothing.
    odd = [
        {"seq": 20, "ts": "2026-11-28T16:00:00Z", "kind": "incident.updated", "data": {"id": "none", "changed": {"x": 1}}},
        {"seq": 21, "ts": "2026-11-28T16:00:00Z", "kind": "incident.updated", "data": {"id": fire["id"], "changed": "all"}},
        {"seq": 22, "ts": "2026-11-28T16:00:00Z", "kind": "incident.created", "data": {"name": "no id"}},
        {"seq": 23, "ts": "2026-11-28T16:00:00Z", "kind": "incident.deleted", "data": {}},
    ]
    first.path.write_text("\n".join(rubbish) + "\n" + good + "\n".join(json.dumps(e) for e in odd) + "\n")
    again = Store(tmp_path)
    assert again.skipped == 5 and again.list_incidents() == [fire]
    assert [e["seq"] for e in again.events_after(0)[0]] == [1, 20, 21, 22, 23]
    assert again.append_event("mission.started", {})["seq"] == 24


def test_a_file_that_is_empty_or_not_there(tmp_path):
    assert Store(tmp_path / "a" / "b").events_after(0) == ([], 0)
    (tmp_path / FILE).write_text("")
    empty = Store(tmp_path)
    assert empty.skipped == 0 and empty.append_event("mission.started", {})["seq"] == 1


def test_what_the_log_does_not_take_leaves_no_trace(store):
    store.append_event("twin.goto", {"x": 1.0})
    for kind, data in (("twin.goto", {"x": float("nan")}), ("twin.goto", {"at": object()}), ("twin.goto", [1, 2]), ("", {}), (7, {})):
        with pytest.raises((TypeError, ValueError)):
            store.append_event(kind, data)
    assert store.events_after(0)[1] == 1 and len(lines(store)) == 1
    # The caller's own dict is not what the log keeps.
    mine = {"x": 1.0, "path": [[0, 0]]}
    store.append_event("twin.goto", mine)
    mine["x"] = 99
    mine["path"].append("more")
    assert store.events_after(1)[0][0]["data"] == {"x": 1.0, "path": [[0, 0]]}


def test_a_disk_that_refuses_changes_nothing(store):
    fire = store.create("fire", 1, 2)
    good = store.path
    store.path = good.parent / "gone" / FILE  # no such folder: every write fails
    for change in (lambda: store.create("fire", 0, 0), lambda: store.update(fire["id"], {"status": "resolved"}), lambda: store.delete(fire["id"]), lambda: store.append_event("twin.goto", {})):
        with pytest.raises(OSError):
            change()
    assert store.list_incidents() == [fire] and store.events_after(0)[1] == 1
    store.path = good  # the disk is back
    assert store.create("fire", 0, 0)["name"] == "Fire 2"
    assert Store(good.parent).list_incidents() == store.list_incidents()


def test_from_many_threads_at_once(store):
    """The server's loop and the twin's thread write at the same time: every event gets its own seq and its own line."""
    errors = []

    def work(n: int) -> None:
        try:
            for i in range(25):
                store.append_event("twin.goto", {"thread": n, "i": i})
                made = store.create("fire", n, i)
                store.update(made["id"], {"status": "confirmed"})
                store.list_incidents()
                store.events_after(0, 5)
                if i % 2:
                    store.delete(made["id"])
        except Exception as e:  # a thread's error would be lost otherwise
            errors.append(e)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    events, last = store.events_after(0)
    total = 8 * (25 * 3 + 12)
    assert [e["seq"] for e in events] == list(range(1, total + 1)) and last == total
    assert lines(store) == events
    incidents = store.list_incidents()
    assert len(incidents) == 8 * 13 and len({i["id"] for i in incidents}) == len(incidents)
    numbers = [int(e["data"]["name"].split()[1]) for e in events if e["kind"] == "incident.created"]
    assert sorted(numbers) == list(range(1, 201))  # "Fire 1" to "Fire 200", no number twice
    assert Store(store.path.parent).list_incidents() == incidents
