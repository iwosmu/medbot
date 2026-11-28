"""The HTTP face: POST /api/v1/<plugin>/<verb> for each tool, GET /api/v1/<plugin>/<name> for each resource.

Bearer token required. Host and Origin are checked as on medbot's other
routes. The OpenAPI schema is at /api/v1/openapi.json.
"""

from __future__ import annotations

import asyncio
import inspect

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from ..api import NoInput, Refused, Unavailable
from ..core import Failed, Hub
from ..grants import Principal

ERRORS = {
    401: {"description": "no valid bearer token"},
    403: {"description": "the token lacks the scope or the robot grant"},
    422: {"description": "the input is wrong"},
    503: {"description": "the capability cannot answer now"},
}


def bearer(request: Request) -> str | None:
    kind, _, token = (request.headers.get("authorization") or "").partition(" ")
    return token.strip() if kind.lower() == "bearer" else None


def principal_of(hub: Hub, request: Request) -> Principal:
    p = hub.tokens.verify(bearer(request))
    if p is None:
        raise HTTPException(401, "a valid bearer token is required", headers={"WWW-Authenticate": "Bearer"})
    return p


async def run(fn, blocking: bool):
    """Run a hub call, and turn its refusals into HTTP answers."""
    try:
        return await asyncio.to_thread(fn) if blocking else fn()
    except Refused as e:
        raise HTTPException(403, str(e)) from None
    except Unavailable as e:
        raise HTTPException(503, str(e)) from None
    except ValidationError as e:
        raise HTTPException(422, [{"loc": err["loc"], "msg": err["msg"]} for err in e.errors(include_url=False, include_input=False)]) from None
    except Failed as e:
        raise HTTPException(500, str(e)) from None


def build_api(hub: Hub, trusted=None) -> FastAPI:
    api = FastAPI(
        title="medbot hub", version=hub.software, docs_url=None, redoc_url=None, openapi_url="/openapi.json",
        description="Every enabled plugin's tools and resources. Send Authorization: Bearer <token> (medbot hub token create). See docs/ARCHITECTURE.md.",
    )  # fmt: skip

    @api.middleware("http")
    async def own_host_only(request: Request, call_next):
        # As medbot's guard: another web page in this browser may not call these routes.
        if trusted is not None and not trusted(request.headers):
            return JSONResponse({"detail": "wrong host or origin"}, status_code=403)
        return await call_next(request)

    for entry, tool in hub.tools():
        model, out = tool.models()

        def endpoint(request: Request, body=None, *, _tool=tool):
            p = principal_of(hub, request)
            return run(lambda: hub.call(_tool.id, p, body, "http"), _tool.blocking)

        async def handler(request: Request, body=None, _endpoint=endpoint):
            return await _endpoint(request, body)

        default = Body(None) if model is NoInput or not model.model_fields else Body(...)
        handler.__signature__ = inspect.Signature([
            inspect.Parameter("request", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=Request),
            inspect.Parameter("body", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=model | None if default.default is None else model, default=default),
        ])  # fmt: skip
        api.add_api_route(
            f"/{entry.name}/{tool.verb}", handler, methods=["POST"], response_model=out, name=tool.id, operation_id=tool.mcp_name,
            summary=tool.summary, description=f"Scope: {tool.scope or 'any valid token'}." + (" Needs a grant for this robot." if tool.robot else ""),
            responses=ERRORS, tags=[entry.name],
        )  # fmt: skip

    for entry, res in hub.resources():

        async def reader(request: Request, _entry=entry.name, _res=res.name):
            p = principal_of(hub, request)
            return await run(lambda: hub.read(_entry, _res, p, "http"), False)

        api.add_api_route(
            f"/{entry.name}/{res.name}", reader, methods=["GET"], response_model=res.model(), name=f"{entry.name}/{res.name}",
            operation_id=f"{entry.name}_{res.name}_resource", summary=res.summary, description=f"Scope: {res.scope or 'any valid token'}.",
            responses=ERRORS, tags=[entry.name],
        )  # fmt: skip
    return api
