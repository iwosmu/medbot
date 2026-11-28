"""The mission event envelope (docs/ARCHITECTURE.md §7), and how it sits in the JSONL log.

A hub event is one line of mission.jsonl, as the panel's log has it:
{"seq", "ts", "kind", "data"}, with the whole envelope under data["event"].
A line the hub did not write (incident.*, mission.started, the twin's) reads
back as an envelope with event_id "local-<seq>", actor system and run unknown.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA = "medbot.event/1"
KIND = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_.]*")
MAX_DATA = 8192  # bytes of JSON
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
# Keys that look like a secret. Such a key in an event's data is refused, at any depth.
SECRET_KEY = re.compile(r"(?i)(.*api_?key.*|.*secret.*|.*passw(or)?d.*|otp|token|access_token|bearer|authorization|.*_key|code)")

Role = Literal["station", "medic", "agent", "staff", "system"]
Face = Literal["python", "http", "mcp", "page", "robot"]
Outcome = Literal["ok", "refused", "failed", "unavailable"]
Run = Literal["stand_in", "staged_hardware", "replay", "unknown"]


def ulid(now: float | None = None) -> str:
    """26 characters, Crockford base32: 48 bits of milliseconds, then 80 random bits. Sorts by time."""
    ms = int((time.time() if now is None else now) * 1000)
    n = (ms << 80) | int.from_bytes(os.urandom(10), "big")
    return "".join(CROCKFORD[(n >> (5 * i)) & 31] for i in range(25, -1, -1))


def utc_ms(now: float | None = None) -> str:
    t = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role
    id: str  # a token id (tok_...), or "medbot" for the system. Never a person's name.


class Origin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    face: Face
    session: str
    seq: int


class Versions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    software: str
    model: str | None = None
    prompt: str | None = None


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_: Literal["medbot.event/1"] = Field(SCHEMA, alias="schema")
    event_id: str
    seq: int | None = None  # the local log's line number; set by the log
    mission_id: str
    robot_id: str
    kind: str
    actor: Actor
    source: Origin
    correlation_id: str | None = None
    revision: int | None = None
    observed_at: str
    recorded_at: str | None = None  # set by the log
    received_at: str | None = None  # set by ClickHouse
    outcome: Outcome | None = None
    run: Run
    versions: Versions
    data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if not KIND.fullmatch(v) or len(v) > 80:
            raise ValueError("kind must be '<family>.<verb>', lower case")
        return v

    @field_validator("data")
    @classmethod
    def _data(cls, v: dict) -> dict:
        check_data(v)
        return v

    def as_dict(self) -> dict:
        return self.model_dump(by_alias=True, mode="json")

    def to_store(self) -> tuple[str, dict]:
        """(kind, data) for Store.append_event: the envelope under data["event"], without the log's own fields."""
        body = self.as_dict()
        for k in ("seq", "recorded_at", "received_at"):
            body.pop(k)
        return self.kind, {"event": body}


def check_data(data: dict) -> None:
    """Raises ValueError for data that is too large, not JSON, or holds a key that looks like a secret."""
    try:
        raw = json.dumps(data, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise ValueError(f"data must be JSON: {e}") from None
    if len(raw.encode()) > MAX_DATA:
        raise ValueError(f"data is larger than {MAX_DATA} bytes")

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for k, inner in v.items():
                if SECRET_KEY.fullmatch(str(k)):
                    raise ValueError(f"data may not hold '{k}': it looks like a secret")
                walk(inner)
        elif isinstance(v, list):
            for inner in v:
                walk(inner)

    walk(data)


def from_store(line: dict, mission_id: str = "", robot_id: str = "") -> Envelope:
    """One event of the log, as an envelope. A line the hub did not write is lifted (see the module's note)."""
    data = line.get("data") if isinstance(line.get("data"), dict) else {}
    body = data.get("event")
    if isinstance(body, dict) and body.get("schema") == SCHEMA:
        try:
            return Envelope.model_validate(body | {"seq": line.get("seq"), "recorded_at": line.get("ts")})
        except ValueError:
            pass  # a hand-edited line: lift it as it is
    seq = line.get("seq") if type(line.get("seq")) is int else 0
    lifted = {
        "event_id": f"local-{seq}", "seq": seq, "mission_id": mission_id, "robot_id": robot_id,
        "kind": line.get("kind") if isinstance(line.get("kind"), str) and KIND.fullmatch(line.get("kind")) else "log.unreadable",
        "actor": {"role": "system", "id": "medbot"}, "source": {"face": "python", "session": "log", "seq": seq},
        "observed_at": line.get("ts") or "", "recorded_at": line.get("ts"), "run": "unknown", "versions": {"software": "unknown"},
    }  # fmt: skip
    env = Envelope.model_validate(lifted | {"data": {}})
    env.data = data  # as the log has it: the panel's own lines are not checked for secret-looking keys
    return env
