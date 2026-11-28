"""The capability hub: a host that side projects install into, open to agents (docs/ARCHITECTURE.md).

api.py       what a plugin sees: Plugin, Tool, Resource, Setting, Status, Call
registry.py  finds plugins (entry-point group medbot.capabilities) and checks their manifests
core.py      Hub: grants, events, and call(), the one way every face runs a tool
envelope.py  the mission event envelope, and how it sits in the JSONL log
grants.py    roles, scopes, robot grants, hashed tokens
config.py    <data-dir>/hub.toml
faces/       HTTP (/api/v1) and MCP (/mcp/, stdio)
builtin/     medbot's own plugins: hub, position, map, record, incidents; assess, camera, drive declared
mount.py     mount_hub(): the one line in create_app
cli.py       medbot hub ..., medbot-mcp
page/        the /hub page

Nothing here sends to the robot.
"""

from .api import Call, Plugin, Resource, Setting, Status, Tool
from .mount import mount_hub

__all__ = ["Call", "Plugin", "Resource", "Setting", "Status", "Tool", "mount_hub"]
