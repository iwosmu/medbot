"""The mission log: one append-only JSONL file, and the incidents its events add up to.

Every change is one event, one line of `mission.jsonl` in the mission's
folder (folder.py: one for each map, under the data folder). Nothing in
the file is ever rewritten. The incidents are not stored
on their own: at the start the file is read and each event applied in
order, with the same code that applies an event when it is written, so what
is in memory and what a restart gives cannot differ.

Everything else talks to the Store class only. Another database (issue #12,
ClickHouse) takes its place by giving the same methods.
"""

from __future__ import annotations

import bisect
import json
import logging
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

log = logging.getLogger("medbot.incidents")

FILE = "mission.jsonl"
TYPES = [
    {"type": "fire", "label": "Fire", "plural": "Fires"},
    {"type": "casualty", "label": "Injured person", "plural": "Injured people"},
    {"type": "hazard", "label": "Hazard", "plural": "Hazards"},
    {"type": "blocked", "label": "Blocked path", "plural": "Blocked paths"},
    {"type": "access_point", "label": "Access point", "plural": "Access points"},
    {"type": "note", "label": "Note", "plural": "Notes"},
    # A person for the simulated search to find (twin/search.py): the operator drops one where the search should look.
    {"type": "sim_person", "label": "Person (simulation)", "plural": "People (simulation)"},
]
LABELS = {t["type"]: t["label"] for t in TYPES}
STATUSES = ("open", "confirmed", "resolved", "false_alarm")
FIELDS = ("name", "type", "note", "x", "y", "z", "status", "outcome")  # what an update may change
ONLY_ONE = "access_point"  # the twin's signal model starts from it: there is one place, not two
BLOCKS = "blocked"  # the twin keeps away from these
SIM_PERSON = "sim_person"  # the simulated search looks for these
IN_FORCE = ("open", "confirmed")  # a Blocked path tag that is resolved, or was a false alarm, blocks nothing
ID_LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789"


class Taken(ValueError):
    """There is already an access point, and this change would make a second one."""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    """The mission log in one file. Every method may be called from the server's loop and from a thread.

    'now' gives the time as the log writes it; tests pass their own.
    'skipped' counts the lines of the file that could not be read.
    """

    def __init__(self, folder: Path, now: Callable[[], str] = utc_now) -> None:
        self.path = Path(folder) / FILE
        self.skipped = 0
        self._now = now
        self._lock = threading.RLock()  # create() calls update() for the second access point
        self._events: list[dict] = []
        self._seqs: list[int] = []  # the events' seq, in step with _events: events_after() looks here
        self._incidents: dict[str, dict] = {}  # in the order they were made
        self._used_ids: set[str] = set()  # also of deleted incidents: the log still names them
        self._numbers: dict[str, int] = {}  # for each type, the highest number a name of it has had
        self._cut_off = False  # the file ends in the middle of a line
        # The name of the area a point is in (medbot.areas sets it), for the events of a tag made or moved: "area".
        self.area_of: Callable[[float, float], str | None] | None = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._load()

    # --- the file -------------------------------------------------------------

    def _load(self) -> None:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return
        events = []
        for line in raw.split(b"\n"):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
                good = isinstance(event, dict) and type(event.get("seq")) is int and isinstance(event.get("kind"), str)
                good = good and isinstance(event.get("ts"), str) and isinstance(event.get("data"), dict)
            except (ValueError, RecursionError):
                good = False
            if good:
                events.append(event)
            else:  # the laptop died in the middle of a write, or somebody edited the file: the rest still counts
                self.skipped += 1
        if self.skipped:
            log.warning("%s: %d line(s) could not be read and were skipped", self.path, self.skipped)
        events.sort(key=lambda e: e["seq"])  # they are in order already, unless two servers wrote to one folder
        for event in events:
            self._apply(event)
        self._events = events
        self._seqs = [e["seq"] for e in events]
        # A last line with no end would swallow the next event too: end it before anything is added.
        self._cut_off = bool(raw) and not raw.endswith(b"\n")

    def _write(self, kind: str, data: dict, ts: str | None = None) -> dict:
        """Add one event: to the file first, then to memory. Raises OSError when the disk refuses,
        TypeError or ValueError for data JSON cannot carry; nothing has changed then."""
        with self._lock:
            event = {"seq": (self._seqs[-1] if self._seqs else 0) + 1, "ts": ts or self._now(), "kind": kind, "data": data}
            # NaN is refused: the page's JSON.parse would fail on the whole answer.
            line = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(("\n" if self._cut_off else "") + line + "\n")
                    f.flush()
                    os.fsync(f.fileno())  # a battery that dies takes the last moments with it otherwise
            except OSError:
                self._cut_off = True  # part of the line may be there: the next one must not join it
                raise
            self._cut_off = False
            event = json.loads(line)  # what memory holds is what the file holds, not the caller's own dict
            self._events.append(event)
            self._seqs.append(event["seq"])
            self._apply(event)
            return event

    def _apply(self, event: dict) -> None:
        """What one event does to the incidents. The same at the start (from the file) and at a write.

        An event that does not fit (a hand-edited file) changes nothing.
        """
        kind, data = event["kind"], event["data"]
        if kind == "incident.created":
            if isinstance(data.get("id"), str):
                incident = dict(data)  # a copy: later changes must not reach back into the event
                incident.pop("area", None)  # the event's word on where it was (medbot.areas), not a field of the tag
                self._incidents[incident["id"]] = incident
                self._used_ids.add(incident["id"])
                self._count_name(incident)
        elif kind == "incident.updated":
            incident = self._incidents.get(data.get("id"))
            if incident is not None and isinstance(data.get("changed"), dict):
                incident.update(data["changed"])
                incident["updated_at"] = event["ts"]
                self._count_name(incident)
        elif kind == "incident.deleted":
            self._incidents.pop(data.get("id"), None)

    # --- names and ids ----------------------------------------------------------

    def _count_name(self, incident: dict) -> None:
        number = self._number_in(incident.get("name"), incident.get("type"))
        if number:
            self._numbers[incident["type"]] = max(self._numbers.get(incident["type"], 0), number)

    @staticmethod
    def _number_in(name, type) -> int:
        """The 2 of "Fire 2" for a fire; 0 for any other name."""
        if not isinstance(name, str) or type not in LABELS:
            return 0
        m = re.fullmatch(re.escape(LABELS[type]) + r" (\d{1,9})", name)
        return int(m.group(1)) if m else 0

    def _next_name(self, type: str) -> str:
        # One past the highest number ever used, also by an incident deleted since: the log still says "Fire 2".
        return f"{LABELS[type]} {self._numbers.get(type, 0) + 1}"

    def _new_id(self) -> str:
        while True:
            id = "".join(secrets.choice(ID_LETTERS) for _ in range(4))
            if id not in self._used_ids:
                return id

    def _the_only_one(self, but: str | None = None) -> dict | None:
        return next((i for i in self._incidents.values() if i.get("type") == ONLY_ONE and i["id"] != but), None)

    # --- what the rest of medbot calls ---------------------------------------------

    def append_event(self, kind: str, data: dict) -> dict:
        """Add an event of any kind to the log (the twin's come this way). Returns it, with its seq and ts."""
        if not isinstance(kind, str) or not kind or not isinstance(data, dict):
            raise TypeError("an event is a kind (text) and data (a dict)")
        return self._write(kind, data)

    def list_incidents(self) -> list[dict]:
        with self._lock:
            return sorted((dict(i) for i in self._incidents.values()), key=lambda i: str(i.get("created_at", "")))

    def create(self, type: str, x: float, y: float, z: float | None = None, name: str = "", note: str = "", radius: float | None = None,
               source: str | None = None) -> dict:  # fmt: skip
        """Make an incident and return it. With no name it is the label and the next number.

        `radius`: metres; a place found by a search is only this sure (search/locate.py). Not a field the page sends.
        `source`: "sim" on a find of the simulated search (twin/search.py): the panel marks it simulated. Not a field the page sends.

        A second access point is not made: the first one moves there (and
        takes the name or note, when given), and that one is returned.
        """
        with self._lock:
            first = self._the_only_one() if type == ONLY_ONE else None
            if first is not None:
                move = {"x": x, "y": y} | ({} if z is None else {"z": z}) | ({"name": name} if name else {}) | ({"note": note} if note else {})
                return self.update(first["id"], move)
            ts = self._now()
            incident = {
                "id": self._new_id(), "type": type, "name": name or self._next_name(type), "note": note,
                "x": x, "y": y, "z": 0.0 if z is None else z, "status": "open", "outcome": "", "created_at": ts, "updated_at": ts,
            } | ({} if radius is None else {"radius": round(float(radius), 2)}) | ({} if source is None else {"source": str(source)})  # fmt: skip
            self._write("incident.created", incident | self._area(x, y), ts)
            return dict(self._incidents[incident["id"]])

    def update(self, id: str, patch: dict) -> dict | None:
        """Change some of FIELDS and return the incident; None when there is no such incident.

        The event says what changed and what it was. Nothing changed: no
        event. Raises Taken when this would make a second access point.
        """
        with self._lock:
            incident = self._incidents.get(id)
            if incident is None:
                return None
            changed = {k: v for k, v in patch.items() if k in FIELDS and incident.get(k) != v}
            if changed.get("type") == ONLY_ONE and self._the_only_one(but=id) is not None:
                raise Taken("there is already an access point: move that one")
            # "Fire 1" turned into a hazard would be a lie on the map: a name we gave follows the type.
            if "type" in changed and "name" not in patch and self._number_in(incident.get("name"), incident.get("type")):
                changed["name"] = self._next_name(changed["type"])
            if not changed:
                return dict(incident)
            was = {k: incident.get(k) for k in changed}
            now = incident | changed
            # The name and type as they are after the change: a line of the log reads without looking the incident up.
            moved = self._area(now.get("x"), now.get("y")) if "x" in changed or "y" in changed else {}
            self._write("incident.updated", {"id": id, "type": now["type"], "name": now["name"], "changed": changed, "was": was} | moved)
            return dict(incident)

    def _area(self, x, y) -> dict:
        """{"area": the name of the area the point is in} for an event, or {}. self.area_of is set by medbot.areas."""
        try:
            name = self.area_of(float(x), float(y)) if self.area_of is not None else None
        except (TypeError, ValueError):
            return {}
        return {"area": name} if name else {}

    def delete(self, id: str) -> bool:
        """Remove an incident; False when there is no such incident. The event keeps what it was."""
        with self._lock:
            incident = self._incidents.get(id)
            if incident is None:
                return False
            self._write("incident.deleted", dict(incident))
            return True

    def events_after(self, after: int = 0, limit: int | None = None) -> tuple[list[dict], int]:
        """The oldest 'limit' events with a seq above 'after' (all of them with no limit), oldest first; and the last seq of the whole log, 0 when it is empty."""
        with self._lock:
            start = bisect.bisect_right(self._seqs, after)
            end = len(self._events) if limit is None else start + max(0, limit)
            return [dict(e) for e in self._events[start:end]], (self._seqs[-1] if self._seqs else 0)

    def access_point(self) -> tuple[float, float] | None:
        """Where the Access point tag is, for the twin's signal model; None when there is none."""
        with self._lock:
            ap = self._the_only_one()
            try:
                return None if ap is None else (float(ap["x"]), float(ap["y"]))
            except (KeyError, TypeError, ValueError):  # a hand-edited file
                return None

    def sim_people(self) -> list[tuple[float, float]]:
        """Where the Person (simulation) tags in force are, for the simulated search: those open or confirmed."""
        return self._places(SIM_PERSON)

    def blocked(self) -> list[tuple[float, float]]:
        """Where the Blocked path tags in force are, for the twin's planner: those open or confirmed."""
        return self._places(BLOCKS)

    def _places(self, type: str) -> list[tuple[float, float]]:
        with self._lock:
            places = []
            for incident in self._incidents.values():
                if incident.get("type") != type or incident.get("status") not in IN_FORCE:
                    continue
                try:
                    places.append((float(incident["x"]), float(incident["y"])))
                except (KeyError, TypeError, ValueError):  # a hand-edited file
                    continue
            return places
