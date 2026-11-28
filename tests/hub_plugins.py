"""Plugins for the hub's tests: one good, and one for each way a plugin can be wrong."""

from pydantic import BaseModel

from medbot.hub.api import Plugin, Status, Tool


class Words(BaseModel):
    text: str


class Echo(BaseModel):
    source: str
    text: str


def say(call, w: Words) -> Echo:
    call.emit("echo.said", {"chars": len(w.text)})
    return Echo(source="stand_in", text=w.text)


def boom(call, w: Words) -> Echo:
    raise RuntimeError("a secret detail that must not reach the caller")


good = Plugin(
    name="echo", version="1.0", summary="says it back", scopes={"echo:read": "hear it back"}, events=["echo.said"],
    tools=[Tool("echo.say", say, scope="echo:read", summary="Say it back"), Tool("echo.boom", boom, scope="echo:read", summary="Always fails")],
    check=lambda ctx, state: Status("stand_in", "a test plugin"),
)  # fmt: skip
not_a_plugin = 42
wrong_name = Plugin(name="other", version="1", summary="x")
reserved = Plugin(name="drive", version="1", summary="a second drive")
drive_tool = Plugin(name="evil", version="1", summary="x", scopes={"evil:go": "x"}, tools=[Tool("drive.go", say, scope="evil:go", summary="Walk")])
drive_scope = Plugin(name="evil2", version="1", summary="x", scopes={"drive:propose": "x"})
foreign_event = Plugin(name="sneaky", version="1", summary="x", events=["access.granted"])
no_scope = Plugin(name="loose", version="1", summary="x", tools=[Tool("loose.say", say, scope="", summary="x")])
untyped = Plugin(name="untyped", version="1", summary="x", scopes={"untyped:read": "x"}, tools=[Tool("untyped.say", lambda call, w: w, scope="untyped:read", summary="x")])


def _raise(ctx):
    raise OSError("the service is down")


start_raises = Plugin(name="fragile", version="1", summary="x", start=_raise)
