"""The data folder (--data-dir): one medbot writes there at a time, and each map has a mission of its own.

    <data-dir>/medbot.lock              held while a medbot runs on this folder
    <data-dir>/<map name>/mission.jsonl  the mission of that map (store.py)
    <data-dir>/_no-map/mission.jsonl     the mission of a medbot started with no --map

Two medbots on one folder each counted `seq` on their own and wrote the
same numbers into one file. And one file for every map put the tags of one
place on the map of another. Until 2026-11-28 the file was
<data-dir>/mission.jsonl: `adopt_old` moves such a file to where it belongs.

Standard library only.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows has no flock: there the folder is not held, and medbot says so
    fcntl = None

from .store import FILE

log = logging.getLogger("medbot.incidents")

LOCK = "medbot.lock"
NO_MAP = "_no-map"  # no map's name becomes this: see mission_name


class InUse(ValueError):
    """Another medbot holds the data folder. The text is one plain line for the operator."""


class Hold:
    """The data folder, held by this process: a second medbot on it stops at its start.

    The lock is the system's (flock) on the open file, not the file being
    there: when the process ends, however it ends, the system frees it. So
    a crash never leaves the folder stuck, and `medbot.lock` lying in the
    folder means nothing by itself. The number in it is the process that
    held the folder last, for the line the second medbot prints.
    """

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self._file = None

    def take(self) -> None:
        """Hold the folder, or raise InUse. Holding it twice is holding it."""
        if self._file is not None:
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        f = open(self.data_dir / LOCK, "a+", encoding="utf-8")  # "a+": made when it is not there, never emptied by the one who does not get it
        if fcntl is None:
            log.warning("%s: this system cannot hold a folder; start one medbot on it only", self.data_dir)
        else:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                f.seek(0)
                holder = f.read(40).strip()
                f.close()
                who = f" (process {holder})" if holder.isdigit() else ""
                raise InUse(f"the data folder {self.data_dir} is in use by another medbot{who}: stop that one, or give this one a folder of its own with --data-dir") from None
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()}\n")
        f.flush()
        self._file = f

    def release(self) -> None:
        if self._file is not None:
            self._file.close()  # closing frees the lock
            self._file = None


def mission_name(map_name: str | None) -> str:
    """The folder of a map's mission under the data folder: the map's name, made safe as a file name.

    Letters, digits, '.', '-' and '_' stay; anything else becomes '-'. A
    name that would start with '.' or '_' gets "map" in front, so no map's
    folder is hidden, is '..', or is the folder of no map.
    """
    if map_name is None:
        return NO_MAP
    name = re.sub(r"[^\w.-]+", "-", str(map_name))
    return name if name and name[0] not in "._" else "map" + name


def _last_map(path: Path) -> str | None:
    """The map the last 'mission.started' with a map names; None when the log names none."""
    last = None
    for line in path.read_bytes().split(b"\n"):
        try:
            event = json.loads(line)
            if event["kind"] == "mission.started" and isinstance(event["data"]["map"], str):
                last = event["data"]["map"]
        except (ValueError, KeyError, TypeError, RecursionError):
            continue  # not an event, or one of another kind: the store counts those, not this
    return last


def adopt_old(data_dir: Path) -> str | None:
    """Move <data-dir>/mission.jsonl, the layout until 2026-11-28, to the mission it belongs to. Says what it did, or None.

    It belongs to the last map its 'mission.started' lines name: tags are
    put on a map, and a start with no map has none to put them on. A log
    that names no map goes to the mission of no map. The file is moved
    whole and never changed. When that mission has a log already, the old
    file stays where it is and nothing reads it: it is not lost, and not
    mixed into another log either. Call it while holding the folder.
    """
    old = Path(data_dir) / FILE
    if not old.is_file():
        return None
    try:
        new = Path(data_dir) / mission_name(_last_map(old)) / FILE
        if new.exists():
            return f"{old}: a mission log of the old layout. It was left as it is and is not read: {new} is there already"
        new.parent.mkdir(parents=True, exist_ok=True)
        os.replace(old, new)  # in one folder tree: the file is there whole, or it has not moved
    except OSError as e:
        return f"{old}: a mission log of the old layout. It was left as it is and is not read: {e.strerror or type(e).__name__}"
    return f"{old}: a mission log of the old layout, moved to {new}"
