"""Who may call what: roles, scopes, robot grants, and the tokens that carry them (docs/ARCHITECTURE.md §8).

A token is mbh_<id>.<secret>. It is printed once. The file keeps its SHA-256,
never the token. A request is checked by id with a constant-time compare. The
file is read again when it changes, so a revoke takes effect at the next request.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ROLES = ("station", "medic", "agent", "staff")
FILE = "hub-tokens.json"
ID_LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789"
TOKEN = re.compile(r"mbh_([a-z0-9]{10})\.([A-Za-z0-9_-]{43})")
TTL_DEFAULT_S = {"agent": 8 * 3600, "station": 12 * 3600, "medic": 12 * 3600, "staff": 12 * 3600}
TTL_MAX_S = 30 * 24 * 3600
# A scope with one of these levels changes something. An agent holds one only with --allow-write.
WRITE_LEVELS = {"append", "write", "propose", "stop", "confirm", "run", "connect", "admin", "speak"}
# Scopes each role may never hold. An agent never confirms a movement and never touches access.
NEVER = {
    "agent": lambda s: s == "drive:confirm" or s.startswith("access:"),
    "station": lambda s: s == "access:admin",
    "medic": lambda s: s == "access:admin",
    "staff": lambda s: False,
}


def defaults(role: str, known: set[str]) -> set[str]:
    """The scopes a role gets when none are named. An agent must name its own."""
    reads = {s for s in known if s.endswith(":read")}
    if role == "station":
        want = {"position:read", "map:read", "incidents:read", "incidents:write", "record:read", "drive:read", "drive:stop"}
    elif role == "medic":
        want = (reads - {"camera:read"}) | {"record:append", "drive:read", "drive:stop", "drive:propose"}
    elif role == "staff":
        want = set(known)
    else:
        want = set()
    return want & known


@dataclass(frozen=True)
class Principal:
    """Who calls. 'system' is medbot's own code (the Python face); no token can be a system."""

    token_id: str
    role: str
    scopes: frozenset[str]
    robots: frozenset[str]
    expires_at: float | None = None
    every_scope: bool = False

    @classmethod
    def system(cls) -> Principal:
        return cls("medbot", "system", frozenset(), frozenset(), None, every_scope=True)

    @property
    def actor_id(self) -> str:
        return "medbot" if self.role == "system" else f"tok_{self.token_id}"

    def allows(self, scope: str) -> bool:
        return self.every_scope or not scope or scope in self.scopes

    def on_robot(self, robot_id: str) -> bool:
        return self.every_scope or robot_id in self.robots


def parse_ttl(text: str) -> int:
    """'30m', '8h', '2d' or seconds -> seconds. Raises ValueError."""
    m = re.fullmatch(r"(\d{1,6})([smhd]?)", text.strip())
    if not m:
        raise ValueError("a time is like 30m, 8h or 2d")
    n = int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    if not 60 <= n <= TTL_MAX_S:
        raise ValueError("a token lives from 1 minute to 30 days")
    return n


@dataclass
class TokenStore:
    """The tokens of one data folder, in hub-tokens.json (mode 0600)."""

    path: Path
    _records: dict[str, dict] = field(default_factory=dict)
    _stamp: tuple[int, int] | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @classmethod
    def at(cls, data_dir: Path) -> TokenStore:
        return cls(Path(data_dir) / FILE)

    def _read(self) -> None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            self._records, self._stamp = {}, None
            return
        stamp = (st.st_mtime_ns, st.st_size)
        if stamp == self._stamp:
            return
        try:
            raw = json.loads(self.path.read_text())
            records = {r["id"]: r for r in raw.get("tokens", []) if isinstance(r, dict) and isinstance(r.get("id"), str)}
        except (OSError, ValueError, AttributeError, TypeError):
            records = {}  # a damaged file lets nobody in
        self._records, self._stamp = records, stamp

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"tokens": list(self._records.values())}, f, indent=1)
        os.replace(tmp, self.path)
        self._stamp = None

    def records(self) -> list[dict]:
        """Every token, without its hash."""
        with self._lock:
            self._read()
            return [{k: v for k, v in r.items() if k != "hash"} for r in self._records.values()]

    def create(self, role: str, scopes: set[str], robots: set[str], label: str, ttl_s: int, known: set[str], allow_write: bool = False) -> tuple[str, dict]:
        """Make a token. Returns (the token, its record). Raises ValueError that says what is wrong."""
        if role not in ROLES:
            raise ValueError(f"the role must be one of {', '.join(ROLES)}")
        scopes = set(scopes) or defaults(role, known)
        if not scopes:
            raise ValueError("name the scopes this token may use (--scope); an agent gets none by default")
        unknown = sorted(scopes - known)
        if unknown:
            raise ValueError(f"no installed plugin defines {', '.join(unknown)}")
        never = sorted(s for s in scopes if NEVER[role](s))
        if never:
            raise ValueError(f"a {role} may never hold {', '.join(never)}")
        writes = sorted(s for s in scopes if s.partition(":")[2] in WRITE_LEVELS)
        if role == "agent" and writes and not allow_write:
            raise ValueError(f"an agent is read-only by default; {', '.join(writes)} needs --allow-write")
        if not robots:
            raise ValueError("name the robots this token may touch")
        if not 60 <= ttl_s <= TTL_MAX_S:
            raise ValueError("a token lives from 1 minute to 30 days")
        with self._lock:
            self._read()
            id = "".join(secrets.choice(ID_LETTERS) for _ in range(10))
            token = f"mbh_{id}.{secrets.token_urlsafe(32)}"
            now = time.time()
            record = {
                "id": id, "hash": hashlib.sha256(token.encode()).hexdigest(), "role": role, "scopes": sorted(scopes),
                "robots": sorted(robots), "label": " ".join(label.split())[:80], "created_at": round(now),
                "expires_at": round(now + ttl_s), "revoked": False,
            }  # fmt: skip
            self._records[id] = record
            self._save()
        return token, {k: v for k, v in record.items() if k != "hash"}

    def revoke(self, id: str) -> bool:
        id = id.removeprefix("tok_")
        with self._lock:
            self._read()
            if id not in self._records:
                return False
            self._records[id]["revoked"] = True
            self._save()
            return True

    def verify(self, token: str | None, now: float | None = None) -> Principal | None:
        """The principal of a valid token; None for anything else (unknown, wrong, expired, revoked)."""
        m = TOKEN.fullmatch(token or "")
        if not m:
            return None
        with self._lock:
            self._read()
            record = self._records.get(m.group(1))
        if record is None:
            return None
        if not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), str(record.get("hash", ""))):
            return None
        if record.get("revoked") or (now or time.time()) >= float(record.get("expires_at", 0)):
            return None
        return Principal(record["id"], record["role"], frozenset(record.get("scopes", [])), frozenset(record.get("robots", [])), float(record["expires_at"]))
