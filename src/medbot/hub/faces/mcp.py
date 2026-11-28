"""The MCP face: one MCP tool for each hub tool, one MCP resource for each hub resource.

Made from the same manifests as the HTTP face. Over streamable HTTP the
token comes in the Authorization header and is checked by TokenCheck. Over
stdio (medbot-mcp) there is no header: the bridge calls the running medbot's
HTTP face with MEDBOT_HUB_TOKEN, so every check happens in one place.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from typing import Annotated, Any, Awaitable, Callable

from pydantic import AnyHttpUrl, BaseModel, Field, ValidationError

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resources import FunctionResource
from mcp.types import ToolAnnotations

from ..api import Refused, Tool, Unavailable
from ..core import Failed, Hub

INSTRUCTIONS = (
    "medbot: a search-and-rescue robot (Cerber) in a staged, fictional drill. Call hub_plugins first: it lists what is "
    "installed, each tool's scope, and your own scopes. Every answer says whether its data is live, stale, a stand-in or a "
    "fixture: say so when you use it. No tool here can move the robot."
)

Invoke = Callable[[Tool, dict], Awaitable[Any]]


class TokenCheck(TokenVerifier):
    """The hub's tokens, for the MCP SDK's bearer check."""

    def __init__(self, hub: Hub) -> None:
        self.hub = hub

    async def verify_token(self, token: str) -> AccessToken | None:
        p = self.hub.tokens.verify(token)
        if p is None:
            return None
        return AccessToken(token=token, client_id=p.token_id, scopes=sorted(p.scopes), expires_at=int(p.expires_at) if p.expires_at else None)


def description(tool: Tool) -> str:
    need = f"Scope: {tool.scope}." if tool.scope else "Any valid token."
    return f"{tool.summary}. {need}" + (" Needs a grant for this robot." if tool.robot else "")


def tool_function(tool: Tool, invoke: Invoke) -> Callable:
    """A function whose signature is the tool's input model, field by field: the SDK makes the same JSON schema from it."""
    model, out = tool.models()

    async def fn(**kwargs):
        return await invoke(tool, kwargs)

    params, notes = [], {}
    for name, f in model.model_fields.items():
        extra = [*f.metadata] + ([Field(description=f.description)] if f.description else [])
        annotation = Annotated[(f.annotation, *extra)] if extra else f.annotation
        default = inspect.Parameter.empty if f.is_required() else f.get_default(call_default_factory=True)
        params.append(inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation))
        notes[name] = annotation
    fn.__signature__ = inspect.Signature(params, return_annotation=out)
    fn.__annotations__ = notes | {"return": out}
    fn.__name__ = tool.mcp_name
    fn.__doc__ = tool.summary
    return fn


def local_invoke(hub: Hub, fallback=None) -> Invoke:
    """Run the tool in this process, as the caller whose token came with the request."""

    async def invoke(tool: Tool, kwargs: dict):
        token = get_access_token()
        principal = hub.tokens.verify(token.token) if token else fallback
        try:
            call = lambda: hub.call(tool.id, principal, kwargs, "mcp", f"mcp-{principal.actor_id}" if principal else None)  # noqa: E731
            return await asyncio.to_thread(call) if tool.blocking else call()
        except (Refused, Unavailable, Failed) as e:
            raise ToolError(str(e)) from None
        except ValidationError as e:
            raise ToolError("; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors(include_url=False, include_input=False))) from None

    return invoke


def build_mcp(hub: Hub, *, port: int | None = None, invoke: Invoke | None = None, read=None, started_only: bool = True, fallback=None) -> MCPServer:
    """The MCP server. With a port: bearer tokens are required (streamable HTTP). invoke/read: the stdio bridge's own."""
    auth = {}
    if port is not None:
        base = f"http://127.0.0.1:{port}"
        auth = {
            "token_verifier": TokenCheck(hub),
            "auth": AuthSettings(issuer_url=AnyHttpUrl(base), resource_server_url=AnyHttpUrl(base + "/mcp/"), required_scopes=[], validate_token_resource=False),
        }
    server = MCPServer("medbot", instructions=INSTRUCTIONS, version=hub.software, **auth)
    invoke = invoke or local_invoke(hub, fallback)
    for entry, tool in hub.tools(started_only):
        reads = tool.id.endswith((".get", ".list", ".events", ".cell", ".plugins")) or tool.scope.endswith(":read")
        server.add_tool(
            tool_function(tool, invoke), name=tool.mcp_name, title=tool.id, description=description(tool), structured_output=True,
            annotations=ToolAnnotations(read_only_hint=reads, destructive_hint=False, idempotent_hint=reads, open_world_hint=tool.blocking),
        )  # fmt: skip
    for entry, res in hub.resources(started_only):

        def reader(_entry=entry.name, _res=res.name):
            if read is not None:
                return read(_entry, _res)
            token = get_access_token()
            principal = hub.tokens.verify(token.token) if token else fallback
            try:
                return json.dumps(hub.read(_entry, _res, principal, "mcp").model_dump(mode="json", by_alias=True))
            except (Refused, Unavailable, Failed) as e:
                raise ValueError(str(e)) from None

        server.add_resource(FunctionResource(uri=f"medbot://{entry.name}/{res.name}", name=f"{entry.name}.{res.name}", description=res.summary + (f" Scope: {res.scope}." if res.scope else ""), mime_type="application/json", fn=reader))
    return server
