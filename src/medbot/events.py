"""Link events, one JSON object a line, for the mission database to pick up (issue #12).

    {"t": 1764345600.12, "event": "link-silent"}
    {"t": 1764345603.40, "event": "link-heard"}
    {"t": 1764345603.41, "event": "robot-state", "state": "wait"}

`link-silent` and `link-heard`: the watchdog on the robot stopped or started
answering. `robot-state`: what the watchdog does changed: "back" (walking
back), "listen" (stands between two legs of the walk back and listens for
the link), "wait" (asks the person), "probe" (looks for connection),
"hold" (the phone runs an interview and the robot stays; a watchdog with
--phone-link only, docs/phone-robot-link.md), "drive". "back", "listen"
and "hold" carry "leg": 1, 2, ... (0: the pause before the first leg).

    {"t": 1764345610.02, "event": "robot-state", "state": "listen", "leg": 1}

While the link is silent medbot cannot see the state, so "back" and
"listen" are often missed and the next thing seen is "wait".
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

log = logging.getLogger("medbot.events")


class Events:
    def __init__(self, path: Path | None = None):
        self.path = path

    def write(self, event: str, **fields) -> None:
        """Never raises: the dead-man runs in the same loop."""
        log.info("%s %s", event, fields or "")
        if self.path is None:
            return
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "event": event, **fields}) + "\n")
        except OSError as e:
            log.warning("event not written to %s: %s", self.path, e)
