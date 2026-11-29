"""A scripted voice participant for a contact found by the native station simulator."""

import asyncio
import base64
import io
import json
import math
import wave
from datetime import UTC, datetime

from fastapi import HTTPException, Request

from . import fleet_partners as partners
from .fleet_sites import SimulatedLink

# A repeatable exercise: Gemini selects an opening; the simulated participant has one fixed account.
OPENINGS = (
    "Hello, I am Cerber. Can you hear me, and would you like to speak to a medic?",
    "Hello, this is Cerber. Can you tell me whether you can hear my voice?",
    "Hello, I am here with you. Would you like me to connect you with a medic?",
)
PARTICIPANT = "Yes, I can hear you. I am on the floor by the wall. Please ask a medic to speak with me."


async def _opening(sightings):
    payload = {
        "systemInstruction": {
            "parts": [
                {
                    "text": "Choose one approved opening check-in for a fictional rescue exercise. "
                    "The simulator has seen a person. They have not yet spoken. "
                    "Prefer checking both audibility and whether the person wants a medic."
                }
            ]
        },
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": json.dumps({"simulated_camera_sightings": sightings})}
                ],
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": {"type": "string", "enum": list(OPENINGS)},
        },
    }

    def validate(raw):
        question = json.loads(raw)
        if question not in OPENINGS:
            raise ValueError()
        return {"question": question}

    return await partners._validated_gemini(payload, validate, "exercise check-in")


def _asr_input(audio):
    # Gradium returns 48 kHz 16-bit mono. Average neighbouring samples for its 24 kHz ASR input.
    import sys
    from array import array

    with wave.open(io.BytesIO(audio)) as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (
            1,
            2,
            48000,
        ):
            raise partners.PartnerError(
                502, "Unexpected format for the simulated participant audio."
            )
        samples = array("h")
        samples.frombytes(wav.readframes(wav.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    output = array("h", ((a + b) // 2 for a, b in zip(samples[::2], samples[1::2])))
    if sys.byteorder != "little":
        output.byteswap()
    return output.tobytes()


def mount_checkin(app, fleet):
    in_use = asyncio.Lock()

    @app.post("/api/fleet/{robot_id}/voice/simulated-check-in")
    async def checkin(
        robot_id: str, request: Request, incident_id: str, drill_consent: bool = False
    ):
        fleet.require_robot(request, robot_id)
        if robot_id != "cerber" or not isinstance(
            fleet.drivers[robot_id].link, SimulatedLink
        ):
            raise HTTPException(403, "This exercise requires the station simulator.")
        if not drill_consent:
            raise HTTPException(
                400, "Confirm sending the fictional exercise to Gemini and Gradium."
            )
        mission = fleet.missions[robot_id]
        grant = fleet.auth.robot_grant(request, robot_id)

        def check_contact():
            if not grant or fleet.auth.robot_grant(request, robot_id) != grant:
                raise HTTPException(403, "Robot verification ended.")
            if fleet.missions[robot_id] != mission or fleet.drill_reports.finished(
                robot_id
            ):
                raise HTTPException(409, "The exercise ended.")
            twin = app.state.twin_hub.twin
            search = twin.search.report() if twin.search else {}
            person, reported = search.get("find"), search.get("reported")
            if not person or not reported or reported["id"] != incident_id:
                raise HTTPException(
                    409,
                    "First find and report the simulated person using the planner search.",
                )
            if math.hypot(twin.pose.x - person["x"], twin.pose.y - person["y"]) > 3:
                raise HTTPException(
                    409,
                    "Bring the simulator within 3 m of the reported person to speak.",
                )
            return person

        contact = check_contact()
        if in_use.locked():
            raise HTTPException(409, "A simulated check-in is already running.")
        async with in_use:
            selected = await _opening(contact["seen"])
            check_contact()
            question = selected["question"]
            question_wav = await partners.speak_drill(question)
            check_contact()
            asked_at = datetime.now(UTC).isoformat(timespec="milliseconds")
            fleet.emit(
                robot_id,
                "voice_output",
                source="simulated_checkin",
                correlation_id=incident_id,
            )
            reply_wav = await partners.speak_drill(PARTICIPANT)
            check_contact()
            reply = await partners.transcribe_drill(_asr_input(reply_wav))
            check_contact()
            heard_at = datetime.now(UTC).isoformat(timespec="milliseconds")
            fleet.emit(
                robot_id,
                "voice_input",
                source="simulated_checkin",
                correlation_id=incident_id,
            )
            fleet.emit(
                robot_id,
                "exercise_dialogue",
                source="simulated_checkin",
                correlation_id=incident_id,
            )
            return {
                "mission_id": mission,
                "incident_id": incident_id,
                "source": "simulated_checkin",
                "model": selected["model"],
                "robot_question": question,
                "question_source": "Gemini selection from approved fictional opening prompts",
                "tts_provider": "Gradium",
                "participant_script": PARTICIPANT,
                "participant_audio_source": "synthetic script spoken by Gradium",
                "transcript_source": "Gradium ASR on the synthesized participant audio",
                "asked_at": asked_at,
                "participant_reply": reply,
                "heard_at": heard_at,
                "robot_audio": base64.b64encode(question_wav).decode("ascii"),
                "participant_audio": base64.b64encode(reply_wav).decode("ascii"),
            }
