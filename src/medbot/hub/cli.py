"""medbot hub list|enable|disable|doctor|new|token, and medbot-mcp (the MCP face over stdio).

Every command takes --data-dir (default ~/medbot-data/missions, as medbot's): hub.toml and the tokens live there.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

DATA_DIR = Path("~/medbot-data/missions")


def _hub(data_dir: Path, start: bool = False):
    from .core import Hub

    return Hub(data_dir.expanduser(), start=start)


def _state(hub, row) -> str:
    entry = hub.entry(row["name"])
    return "failed" if entry.error else ("enabled" if entry.enabled else "disabled")


def cmd_list(a) -> int:
    hub = _hub(a.data_dir)
    rows = hub.describe(check=False)
    if a.json:
        print(json.dumps([r | {"state": _state(hub, r), "reason": hub.entry(r["name"]).error or ""} for r in rows], indent=1))
        return 0
    for r in rows:
        where = "built in" if r["builtin"] else (r["package"] or "?")
        print(f"{r['name']:<12} {_state(hub, r):<10} {where}")
        entry = hub.entry(r["name"])
        if entry.error:
            print(f"{'':12} why: {entry.error}")
        for t in r["tools"]:
            print(f"{'':12} tool {t['id']:<22} scope {t['scope'] or '(any token)'}")
        for p in r["planned"]:
            print(f"{'':12} planned {p}")
    return 0


def cmd_enable(a, on: bool) -> int:
    hub = _hub(a.data_dir)
    entry = hub.entry(a.name)
    if entry is None:
        print(f"no installed plugin is called '{a.name}'. Installed: {', '.join(e.name for e in hub.entries)}", file=sys.stderr)
        return 1
    hub.config.set_enabled(a.name, entry.builtin, on)
    hub.config.save()
    print(f"{a.name}: {'enabled' if on else 'disabled'} in {hub.config.path}. Restart medbot to apply it.")
    if entry.error:
        print(f"{a.name} is failed and will not start: {entry.error}", file=sys.stderr)
    return 0


def cmd_doctor(a) -> int:
    hub = _hub(a.data_dir, start=True)
    print(f"hub.toml: {hub.config.path}  mission {hub.config.mission_id}  robot {hub.config.robot_id}  run {hub.config.run}")
    print("(run here, outside medbot: the phone and the map are not loaded, so position and map say unavailable)")
    bad = 0
    for entry in hub.entries:
        st = hub.status(entry)
        bad += st.state == "failed"
        print(f"{entry.name:<12} {st.state:<12} {st.reason}")
        if entry.ok:
            for name in entry.plugin.secrets:
                print(f"{'':12} secret {name}: {'set' if hub.secret(entry, name) else 'not set'}")
    return 1 if bad else 0


def cmd_token(a) -> int:
    from .grants import TTL_DEFAULT_S, parse_ttl

    hub = _hub(a.data_dir)
    if a.action == "list":
        for r in hub.tokens.records():
            left = r["expires_at"] - time.time()
            state = "revoked" if r["revoked"] else ("expired" if left <= 0 else f"{left / 3600:.1f} h left")
            print(f"tok_{r['id']}  {r['role']:<7} {state:<12} {','.join(r['scopes'])}  robots {','.join(r['robots'])}  {r['label']}")
        return 0
    if a.action == "revoke":
        if not a.id:
            print("give the token's id", file=sys.stderr)
            return 1
        ok = hub.tokens.revoke(a.id)
        print("revoked" if ok else "no such token", file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1
    try:
        ttl = parse_ttl(a.ttl) if a.ttl else TTL_DEFAULT_S.get(a.role, 8 * 3600)
        token, record = hub.tokens.create(a.role, set(a.scope or []), set(a.robot or [hub.config.robot_id]), a.label or "", ttl, hub.known_scopes(), a.allow_write)
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    print(token)
    print(f"tok_{record['id']}  {record['role']}  {','.join(record['scopes'])}  robots {','.join(record['robots'])}  expires {time.strftime('%Y-%m-%d %H:%M', time.localtime(record['expires_at']))}", file=sys.stderr)
    print("This is the only time the token is shown. medbot keeps its hash only.", file=sys.stderr)
    return 0


SKELETON = Path(__file__).parent / "skeleton"


def cmd_new(a) -> int:
    name = a.name
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name) or name in ("drive", "access", "hub"):
        print("a plugin's name is lower case letters, digits and _, and not drive, access or hub", file=sys.stderr)
        return 1
    root = Path(a.dir) / f"medbot-{name}"
    if root.exists():
        print(f"{root} exists already", file=sys.stderr)
        return 1
    for src in sorted(SKELETON.rglob("*.tmpl")):
        rel = str(src.relative_to(SKELETON)).removesuffix(".tmpl").replace("NAME", name)
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(src.read_text().replace("__name__", name))
    print(f"wrote {root}: one tool ({name}.hello), one test, a README. Install it: uv pip install -e {root}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="medbot hub", description="The capability hub: installed plugins, tokens (docs/ARCHITECTURE.md).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", type=Path, default=DATA_DIR, help="hub.toml and the tokens live here (default: medbot's, ~/medbot-data/missions)")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("list", parents=[common], help="installed plugins: enabled or not, tools, scopes")
    s.add_argument("--json", action="store_true")
    for name in ("enable", "disable"):
        sub.add_parser(name, parents=[common], help=f"{name} a plugin at the next start").add_argument("name")
    sub.add_parser("doctor", parents=[common], help="start each plugin here and check it: secrets, service, failures")
    s = sub.add_parser("new", parents=[common], help="write a working plugin skeleton: plugins/medbot-<name>/")
    s.add_argument("name")
    s.add_argument("--dir", default="plugins")
    s = sub.add_parser("token", parents=[common], help="make, list or revoke tokens")
    s.add_argument("action", choices=["create", "list", "revoke"])
    s.add_argument("id", nargs="?", help="revoke: the token's id")
    s.add_argument("--role", default="agent", choices=["station", "medic", "agent", "staff"])
    s.add_argument("--scope", action="append", help="repeat for each scope, e.g. --scope record:read")
    s.add_argument("--robot", action="append", help="the robots it may touch (default: this hub's robot)")
    s.add_argument("--label", help="who or what it is for, in a few words (no names of people)")
    s.add_argument("--ttl", help="how long it lives: 30m, 8h, 2d (default 8h for an agent, 12h for others)")
    s.add_argument("--allow-write", action="store_true", help="an agent is read-only unless this is given")
    a = p.parse_args(argv)
    try:
        if a.command == "list":
            return cmd_list(a)
        if a.command in ("enable", "disable"):
            return cmd_enable(a, a.command == "enable")
        if a.command == "doctor":
            return cmd_doctor(a)
        if a.command == "new":
            return cmd_new(a)
        return cmd_token(a)
    except ValueError as e:  # a hub.toml that cannot be read
        print(f"medbot hub: {e}", file=sys.stderr)
        return 1


def mcp_main(argv: list[str] | None = None) -> None:
    """medbot-mcp: the MCP face over stdio. It calls the running medbot's HTTP face with MEDBOT_HUB_TOKEN."""
    import httpx
    from mcp.server.mcpserver.exceptions import ToolError

    from .faces.mcp import build_mcp

    p = argparse.ArgumentParser(prog="medbot-mcp", description="medbot's hub as an MCP server over stdio. Set MEDBOT_HUB_TOKEN (medbot hub token create).")
    p.add_argument("--server", default=os.environ.get("MEDBOT_HUB_SERVER", "http://127.0.0.1:8000"), help="the running medbot (default http://127.0.0.1:8000)")
    p.add_argument("--data-dir", type=Path, default=DATA_DIR, help="the same as the running medbot's: which plugins are enabled")
    a = p.parse_args(argv)
    import logging

    logging.getLogger("httpx").setLevel(logging.WARNING)  # stdout is the MCP stream; keep stderr quiet too
    token = os.environ.get("MEDBOT_HUB_TOKEN", "")
    server = a.server.rstrip("/")
    headers = {"Authorization": f"Bearer {token}"}

    def answer(r: httpx.Response):
        if r.status_code == 200:
            return r.json()
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:200]
        raise ToolError(f"medbot answered {r.status_code}: {detail}")

    async def invoke(tool, kwargs):
        if not token:
            raise ToolError("set MEDBOT_HUB_TOKEN to a token from 'medbot hub token create'")
        plugin_name, verb = tool.id.split(".", 1)
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.post(f"{server}/api/v1/{plugin_name}/{verb}", json=kwargs, headers=headers)
        except httpx.HTTPError as e:
            raise ToolError(f"cannot reach medbot at {server}: {type(e).__name__}") from None
        return tool.models()[1].model_validate(answer(r))

    def read(plugin_name, res_name):
        try:
            r = httpx.get(f"{server}/api/v1/{plugin_name}/{res_name}", headers=headers, timeout=30)
        except httpx.HTTPError as e:
            raise ValueError(f"cannot reach medbot at {server}: {type(e).__name__}") from None
        return json.dumps(answer(r))

    build_mcp(_hub(a.data_dir), invoke=invoke, read=read, started_only=False).run("stdio")
