"""Fictional adult actors on the fleet training floor, with server-observed contact."""

from __future__ import annotations

import asyncio
import json
import math
import random
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from . import fleet_drill_questions
from .fleet_partners import GEMINI_MODEL
from .fleet_sites import SimulatedLink
from .twin.planner import sight
from .twin.sim import Twin

RANGE_M = 2.2
NAMES = ("Alex", "Robin", "Sam")
COLORS = ("#e56836", "#267b98", "#9670bd")
# The three patterns are distributed once per mission. Repeating a question
# gets the same answer and other questions remain consistent with that answer.
SCRIPTS = (
    {
        "check_in": "I feel okay. I'm lying here for the exercise and I can hear you.",
        "help": "I'm okay for now. Please tell the medic where I am.",
        "message": "Please let them know I'm waiting at this spot and can answer questions.",
    },
    {
        "check_in": "I feel shaken and I would feel better if somebody came to sit with me.",
        "help": "Yes, please ask someone to come and stay with me.",
        "message": "Tell the medic that I asked for a person to meet me here.",
    },
    {
        "check_in": "I don't feel okay. I would like to speak with the medic.",
        "help": "Yes. I'd like a member of the drill team to come to me.",
        "message": "Please pass on that I've asked for help and will wait where I am.",
    },
)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    topic: Literal["check_in", "help", "message"]
    gemini_questions: bool = False


@dataclass
class Actor:
    id: str
    name: str
    color: str
    x: float
    y: float
    yaw: float
    approach: tuple[float, float]
    script: dict[str, str]
    turns: dict[str, dict] = field(default_factory=dict)
    questions: dict[str, str] | None = None
    conversation_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def describe(self, twin: Twin) -> dict:
        robot = (twin.pose.x, twin.pose.y)
        target = (self.x, self.y)
        distance = math.dist(robot, target)
        return {
            "id": self.id,
            "name": self.name,
            "color": self.color,
            "x": self.x,
            "y": self.y,
            "yaw": self.yaw,
            "approach": {"x": self.approach[0], "y": self.approach[1]},
            "distance_m": round(distance, 2),
            "nearby": distance <= RANGE_M
            and sight(twin.grid, twin.mask, robot, target),
            "turns": list(self.turns.values()),
        }

    def require_contact(self, twin):
        person = self.describe(twin)
        if not person["nearby"]:
            raise HTTPException(409, "Approach this person with a clear line of sight.")
        return person


def make_actors(twin: Twin, mission: str) -> list[Actor]:
    """Fit a lying figure and a separate robot viewpoint on connected free floor."""
    grid, mask = twin.grid, twin.mask
    if not twin.area or not mask or not grid:
        return []
    stride = max(1, round(0.3 / grid.res))
    rows, cols = np.nonzero(mask.area[1:-1:stride, 1:-1:stride] == twin.area)
    xs, ys = grid.centre(cols * stride, rows * stride)
    home_x, home_y = twin.home
    occupied = (xs - home_x) ** 2 + (ys - home_y) ** 2 < 1.35**2
    scripts = list(SCRIPTS)
    random.Random(mission).shuffle(scripts)
    actors = []
    for i, (dx, dy) in enumerate(((1.65, 0.7), (-2.3, 2.5), (2.4, -3.9))):
        order = np.argsort((xs - home_x - dx) ** 2 + (ys - home_y - dy) ** 2)
        for idx in order[~occupied[order]]:
            x, y = float(xs[idx]), float(ys[idx])
            # The body is up to 1.8 m long. A centre line on the robot's
            # clearance mask leaves room on its sides for shoulders and hands.
            for ax, ay in ((1, 0), (0, 1)):
                if not sight(
                    grid,
                    mask,
                    (x - 0.9 * ax, y - 0.9 * ay),
                    (x + 0.9 * ax, y + 0.9 * ay),
                ):
                    continue
                for side in (-1, 1):
                    approach = (x - side * 1.3 * ay, y + side * 1.3 * ax)
                    if sight(grid, mask, (x, y), approach):
                        actors.append(
                            Actor(
                                f"actor-{i + 1}",
                                NAMES[i],
                                COLORS[i],
                                x,
                                y,
                                math.atan2(ay, ax),
                                approach,
                                scripts[i],
                            )
                        )
                        break
                else:
                    continue
                break
            else:
                continue
            occupied |= (xs - x) ** 2 + (ys - y) ** 2 < 2.7**2
            break
    return actors


class Encounters:
    def __init__(self, fleet, checked_hub):
        self.fleet = fleet
        self.checked_hub = checked_hub
        self.scenes: dict[str, tuple[str, list[Actor]]] = {}
        self.locks = {robot: asyncio.Lock() for robot in fleet.missions}
        self.db = fleet.recorder.db.absolute().as_uri() + "?mode=rw"

    async def simulation(self, request, robot):
        self.fleet.require_robot(request, robot)
        if not isinstance(self.fleet.drivers[robot].link, SimulatedLink):
            raise HTTPException(
                409, "Exercise actors are available on simulated robots."
            )
        return (await self.checked_hub(request, robot)).twin

    async def locate(self, request, robot, person_id):
        twin = await self.simulation(request, robot)
        actor = next((a for a in self.people(robot, twin) if a.id == person_id), None)
        if actor is None:
            raise HTTPException(404, "Unknown exercise participant.")
        return actor, twin

    def people(self, robot, twin):
        mission = self.fleet.missions[robot]
        if robot not in self.scenes or self.scenes[robot][0] != mission:
            self.scenes[robot] = (mission, make_actors(twin, mission))
        return self.scenes[robot][1]

    def evidence(self, robot):
        mission, actors = self.scenes.get(robot, (None, []))
        if mission != self.fleet.missions.get(robot):
            return []
        return [
            {
                "id": a.id,
                "name": a.name,
                "x": a.x,
                "y": a.y,
                "turns": list(a.turns.values()),
            }
            for a in actors
            if a.turns
        ]

    def save(self, mission, robot, actor, turn):
        # Only our three scripted fictional answers can reach this table.
        with closing(sqlite3.connect(self.db, uri=True, timeout=2)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS exercise_dialogue (
                mission_id TEXT NOT NULL, robot_id TEXT NOT NULL, actor_id TEXT NOT NULL,
                topic TEXT NOT NULL, captured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                turn TEXT NOT NULL, PRIMARY KEY(mission_id, robot_id, actor_id, topic)
            )""")
            db.execute(
                "INSERT OR IGNORE INTO exercise_dialogue(mission_id, robot_id, actor_id, topic, turn) VALUES(?,?,?,?,?)",
                (mission, robot, actor.id, turn["topic"], json.dumps(turn)),
            )


def mount_encounters(app: FastAPI, fleet, checked_hub: Callable):
    encounters = fleet.encounters = Encounters(fleet, checked_hub)
    base = "/api/fleet/{robot_id}/encounters"

    @app.get(base)
    async def roster(robot_id: str, request: Request):
        twin = await encounters.simulation(request, robot_id)
        return {
            "mission_id": fleet.missions[robot_id],
            "range_m": RANGE_M,
            "people": [
                person.describe(twin) for person in encounters.people(robot_id, twin)
            ],
        }

    @app.post(base + "/{person_id}/ask")
    async def ask(robot_id: str, person_id: str, request: Request, body: Question):
        fleet.require_robot(request, robot_id)
        grant = fleet.auth.robot_grant(request, robot_id)
        mission = fleet.missions[robot_id]
        actor, twin = await encounters.locate(request, robot_id, person_id)

        def check_contact():
            if (
                grant != fleet.auth.robot_grant(request, robot_id)
                or fleet.missions[robot_id] != mission
            ):
                raise HTTPException(403, "Verify the robot again to continue.")
            person = actor.require_contact(twin)
            if fleet.drill_reports.finished(robot_id) and body.topic not in actor.turns:
                raise HTTPException(409, "This exercise has finished.")
            return person

        # Serialize only this participant while phrasing the interview. Walking,
        # releasing access, and finishing this drill can all proceed during the provider call.
        async with actor.conversation_lock:
            person = check_contact()
            if body.topic in actor.turns:
                return {"person": person, "turn": actor.turns[body.topic]}
            if body.gemini_questions and actor.questions is None and not actor.turns:
                # A scripted interview already under way retains its original questions.
                actor.questions = await fleet_drill_questions.generate_questions() or {}
            async with encounters.locks[robot_id]:
                if await request.is_disconnected():
                    raise HTTPException(409, "The interview request was cancelled.")
                check_contact()
                wording = fleet_drill_questions.SCRIPTED
                source = "scripted"
                if body.gemini_questions and actor.questions is not None:
                    if actor.questions:
                        wording = actor.questions
                        source = "gemini"
                    else:
                        source = "scripted_fallback"
                turn = {
                    "topic": body.topic,
                    "question": wording[body.topic],
                    "question_source": source,
                    "answer": actor.script[body.topic],
                }
                if turn["question_source"] == "gemini":
                    turn["question_model"] = GEMINI_MODEL
                try:
                    await asyncio.to_thread(
                        encounters.save, mission, robot_id, actor, turn
                    )
                except sqlite3.Error:
                    raise HTTPException(
                        503, "Exercise dialogue storage unavailable."
                    ) from None
                actor.turns[body.topic] = turn
                fleet.emit(
                    robot_id,
                    "exercise_dialogue",
                    source="map_simulator",
                    correlation_id=actor.id,
                )
                fleet.require_robot(request, robot_id)
                return {"person": actor.describe(twin), "turn": turn}
