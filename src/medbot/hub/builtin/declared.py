"""Built-in capabilities that are declared but not built: assess, camera, drive.

They are here so agents and the /hub page see them and their scopes. None of
them offers a tool. drive is proposal only: no tool on any face can move the
robot, and STOP and teleop stay on the page (docs/ARCHITECTURE.md §6.7).
"""

from __future__ import annotations

from ..api import Plugin, Status

assess = Plugin(
    name="assess",
    version="0.1.0",
    summary="The first assessment of a person from pictures (assess/, a separate project: local model or Gemini)",
    issue=5,
    owner="iwosmu",
    scopes={"assess:read": "read assessment reports", "assess:run": "ask for an assessment"},
    events=["assess.requested", "assess.reported"],
    planned=["assess.latest", "assess.run"],
    check=lambda ctx, state: Status("not_wired", "assess/ is its own uv project (torch); medbot does not run it yet"),
)

camera = Plugin(
    name="camera",
    version="0.1.0",
    summary="The robot's live picture (MediaMTX, WebRTC to the page); a still frame for a model is planned",
    issue=5,
    owner="iwosmu",
    scopes={"camera:read": "see the camera's state and take a still frame (pictures of people: never a default)"},
    events=["camera.frame_taken"],
    planned=["camera.status", "camera.frame"],
    check=lambda ctx, state: Status("not_wired", "the picture goes to the page only; no still frame yet"),
)

drive = Plugin(
    name="drive",
    version="0.1.0",
    summary="Who drives, STOP, and movement proposals checked by a deterministic gate. Proposal only, not implemented",
    issue=7,
    owner="iwosmu",
    scopes={
        "drive:read": "see who drives and the state of a proposal",
        "drive:propose": "propose a movement; a person must confirm it on the page",
        "drive:stop": "send a stop (one more way; STOP never depends on the hub)",
        "drive:confirm": "confirm a proposal on the page (never an agent)",
    },
    events=["drive.proposed", "drive.confirmed", "drive.refused", "drive.stopped"],
    planned=["drive.status", "drive.propose", "drive.proposal", "drive.stop"],
    check=lambda ctx, state: Status("not_wired", "proposal only, not implemented: no tool can move the robot; STOP and teleop stay on the page"),
)
