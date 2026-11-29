"""Run a fictional rescue through a new loopback simulator and the configured live partners.

    PYTHONPATH=src .venv/bin/python scripts/rehearse_fleet_mission.py --keep-open

Uses Terminal verification, the bundled floor, a simulated participant, and the normal
fleet HTTP routes. Only staged evidence is shared. No physical station is selected.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import os
import re
import secrets
import tempfile
import threading
import time
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import preview_fleet
import uvicorn
from review_rehearsal_clip import review_rehearsal_clip
from staged_encounter import run_encounter

from medbot.fleet_partners import PartnerError

ROBOT = "/api/fleet/cerber"
OBJECTIVE = "Locate the staged participant, approach within two metres, establish voice contact and prepare a handoff for the medic."


def write_json(path, data):
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def post(client, path, body):
    result = client.post(path, json=body)
    if not result.is_success:
        detail = (
            result.json().get("detail")
            if "application/json" in result.headers.get("content-type", "")
            else None
        )
        raise RuntimeError(
            f"{path} returned {result.status_code}: {detail or 'request failed'}"
        )
    return result.json()


def authenticate(client, inbox, password):
    if not isinstance(inbox, preview_fleet.TerminalInbox):
        raise TypeError("This rehearsal requires a local Terminal inbox.")
    post(client, "/api/auth/login", {"username": "medic", "password": password})
    post(client, "/api/auth/login/verify", {"code": inbox.pending[1]})
    post(client, "/api/auth/robots/cerber/challenge", {})
    post(client, "/api/auth/robots/cerber/verify", {"code": inbox.pending[1]})


def record_note(client, payload):
    result = post(client, ROBOT + "/notes", payload)
    if result["status"] == "pending":
        retry = {"consent": True, "retry_note_id": result["note"]["id"]}
        if payload.get("image_base64"):
            retry.update(image_base64=payload["image_base64"], source=payload["source"])
        result = post(client, ROBOT + "/notes", retry)
    if not result.get("note", {}).get("summary"):
        raise RuntimeError(
            f"Gemini mission note was not generated ({result['status']})."
        )
    return result["note"]


def finish_review(client, mission):
    # A transient provider failure leaves the original mission snapshot available for retry.
    body = {"drill_consent": True, "mission_id": mission}
    path = ROBOT + "/drill/finish"
    response = client.post(path, json=body)
    if response.status_code in {502, 503, 504}:
        return post(client, path, body)
    response.raise_for_status()
    return response.json()


def audit_rehearsal(output: Path) -> dict:
    """Compare the archived simulator evidence at the frozen mission cut-off, offline."""

    def load(name):
        return json.loads((output / f"{name}.json").read_text(encoding="utf-8"))

    mission, review = load("mission"), load("after-action")
    encounter, track = load("encounter"), load("encounter-track")
    receipt, video = load("clip-receipt"), load("full-video-review")
    dialogue, handoff = load("dialogue"), load("handoff")
    opening, contact = load("opening-note"), load("contact-note")
    evidence = review["evidence"]
    timeline = evidence["T2"]["events"]
    incident_id = dialogue["incident_id"]
    clip_id = receipt["clip"]["clip_id"]
    kinds = [event["kind"] for event in timeline]

    def matches(kind, correlation=None):
        return [
            event
            for event in timeline
            if event["kind"] == kind
            and (correlation is None or event.get("correlation_id") == correlation)
        ]

    marker = track["person_tag"]
    last_pose = track["samples"][-1]["pose"]
    measured_range = math.hypot(
        last_pose["x"] - marker["x"], last_pose["y"] - marker["y"]
    )
    at_final_pose = any(
        math.hypot(e["x"] - last_pose["x"], e["y"] - last_pose["y"]) <= 0.02
        for e in matches("simulated_arrived")
    )
    media = (output / "robot-camera.webm").read_bytes()
    digest = hashlib.sha256(media).hexdigest()
    capture = receipt["capture"]
    duration_ms = round(1000 * capture["video_duration_s"])
    with wave.open(str(output / "check-in.wav"), "rb") as wav:
        audio_seconds = wav.getnframes() / wav.getframerate()
        recorded_speech = wav.getnchannels() == 1 and any(
            wav.readframes(wav.getnframes())
        )

    times = [datetime.fromisoformat(event["captured_at"]) for event in timeline]
    stages = iter(kinds)
    required_in_order = (
        "mission_started",
        "robot_verified",
        "reference_requested",
        "reference_returned",
        "mission_note_saved",
        "simulated_search_started",
        "simulated_person_found",
        "simulated_person_reported",
        "simulated_arrived",
        "camera_clip_saved",
        "voice_output",
        "voice_input",
        "exercise_dialogue",
        "mission_note_saved",
        "handoff_ready",
        "handoff_reviewed",
    )
    events_ordered = all(stage in stages for stage in required_in_order)
    frozen_notes = {
        row["note_id"]: row
        for row in evidence.values()
        if isinstance(row, dict) and "note_id" in row
    }
    note_ids = [opening["id"], contact["id"]]
    clouds = evidence["C1"]
    local_counts = evidence["T1"]["counts"]
    reply = dialogue["participant_reply"].strip()
    script_words = re.findall(r"\w+", dialogue["participant_script"].casefold())
    transcript_words = re.findall(r"\w+", reply.casefold())
    checks = {
        "same_simulated_mission": mission["simulated"] is True
        and evidence["T1"]["transport"] == "simulated"
        and all(
            item["mission_id"] == mission["mission_id"]
            for item in (encounter, track, dialogue, handoff, video, review)
        ),
        "staged_contact_reported": marker["type"] == "sim_person"
        and track["reported_incident"]["id"]
        == incident_id
        == encounter["reported_incident"]["id"]
        and bool(
            matches("incident_created", marker["id"])
            and matches("simulated_person_reported", incident_id)
        ),
        "arrived_within_two_metres": at_final_pose
        and 0 <= measured_range <= 2.0
        and abs(measured_range - encounter["approach"]["distance_to_person_m"]) <= 0.02,
        "recording_matches_full_video_review": video["clip_id"]
        == clip_id
        == encounter["clip"]["clip_id"]
        and len(media) == receipt["clip"]["bytes"] == video["bytes"]
        and digest == video["sha256"]
        and duration_ms == video["duration_ms"] > 0
        and capture["kind"] == video["source"] == "synthetic_camera_replay"
        and bool(video["visual_summary"].strip() and video["model"])
        and any(
            e.get("duration_ms") == duration_ms
            and e.get("frame_count") == capture["frame_count"]
            for e in matches("camera_clip_saved", clip_id)
        ),
        "staged_voice_and_transcription": dialogue["source"] == "simulated_checkin"
        and dialogue["tts_provider"] == "Gradium"
        and "Gradium ASR" in dialogue["transcript_source"]
        and bool(
            recorded_speech
            and audio_seconds > 1
            and dialogue["robot_question"]
            and reply
        )
        and encounter["transcript"] == dialogue
        and video["scripted_dialogue_summary"] == reply
        and all(
            matches(kind, incident_id)
            for kind in ("voice_output", "voice_input", "exercise_dialogue")
        ),
        "medic_notes_and_approved_handoff": len(set(note_ids)) == 2
        and all(
            item["status"] == "ready"
            and bool(item["summary"])
            and frozen_notes.get(item["id"], {}).get("created_at") == item["created_at"]
            for item in (opening, contact)
        )
        and contact["frame_source"] == "local_recording"
        and reply in contact["conversation_outcome"]
        and video["visual_summary"] in contact["conversation_outcome"]
        and frozen_notes[contact["id"]]["operator_reported_conversation_outcome"]
        == contact["conversation_outcome"]
        and handoff["status"] == "approved"
        and bool(handoff["summary"])
        and evidence["H1"]["summary"] == handoff["summary"],
        "utc_milestones_in_order": events_ordered
        and all(t.utcoffset() == timedelta(0) for t in times)
        and times == sorted(times)
        and evidence["T2"]["timezone"] == "UTC",
        "clickhouse_matches_frozen_local_counts": clouds["status"] == "queried"
        and clouds["counts_match_local"] is True
        and bool(local_counts)
        and local_counts == clouds["counts"],
    }
    return {
        "mission_id": mission["mission_id"],
        "objective": mission["objective"],
        "scope": "fictional simulator rehearsal",
        "all_measured_checks_passed": all(checks.values()),
        "checks": checks,
        "measurements": {
            "incident_id": incident_id,
            "clip_id": clip_id,
            "clip_sha256": digest,
            "clip_bytes": len(media),
            "video_duration_ms": duration_ms,
            "video_model": video["model"],
            "range_to_marker_m": round(measured_range, 4),
            "staged_audio_seconds": round(audio_seconds, 3),
            "script_and_transcript_words_match": script_words == transcript_words,
            "note_ids": note_ids,
            "utc_milestones": len(times),
            "frozen_local_rows": sum(local_counts.values()),
            "frozen_clickhouse_rows": sum(clouds["counts"].values()),
        },
        "original_model_verdict": {"model": review["model"], **review["outcome"]},
    }


def rehearse(client, output):
    """Operate only the newly started, verified simulator returned by the launcher."""
    overview = client.get(ROBOT + "/overview").raise_for_status().json()
    if not (overview["site"]["simulated"] and overview["control"]):
        raise RuntimeError("The rehearsal requires a verified simulated Cerber 01.")
    mission = overview["mission_id"]
    print(f"Mission {mission} · {output}", flush=True)
    write_json(
        output / "mission.json",
        {"mission_id": mission, "objective": OBJECTIVE, "simulated": True},
    )

    print(
        "Researching the public venue from the simulator's assigned GPS pin…",
        flush=True,
    )
    venue = post(client, ROBOT + "/research", {})
    if (
        not venue.get("sources")
        or venue["location_context"]["origin"] != "simulation_pin"
    ):
        raise RuntimeError(
            "The venue lookup did not return cited public sources for the simulator pin."
        )
    write_json(output / "venue.json", venue)

    initial = record_note(client, {"consent": True, "objective": OBJECTIVE})
    write_json(output / "opening-note.json", initial)
    print(
        "Exploring, approaching the participant, recording the camera replay and conducting a staged voice check-in…",
        flush=True,
    )
    encounter = run_encounter(client, output)
    if encounter["mission_id"] != mission:
        raise RuntimeError(
            "The encounter and the research belong to different missions."
        )
    write_json(output / "encounter.json", encounter)

    capture = encounter["capture"]
    if capture["kind"] != "synthetic_camera_replay":
        raise RuntimeError("Only the replay rendered by this rehearsal can be shared.")
    print("Reviewing the entire rendered camera clip with Gemini…", flush=True)
    dialogue = json.loads((output / "dialogue.json").read_text(encoding="utf-8"))
    reply = dialogue["participant_reply"]
    video_review = asyncio.run(
        review_rehearsal_clip(
            (output / "robot-camera.webm").read_bytes(),
            mission_id=mission,
            clip_id=encounter["clip"]["clip_id"],
            recorded_at=capture["capture_started_at"],
            duration_ms=round(capture["video_duration_s"] * 1000),
            scripted_transcript=reply,
        )
    )
    write_json(output / "full-video-review.json", video_review)
    still = base64.b64encode((output / "selected-still.jpg").read_bytes()).decode(
        "ascii"
    )
    range_m = encounter["approach"]["distance_to_person_m"]
    # Preserve provenance when these observations enter the notebook and the medic's handoff.
    conversation = (
        f"Simulated range {range_m:.2f} m. Staged reply (Gradium): “{reply}”. "
        f"Full simulated video ({video_review['model']}): {video_review['visual_summary']}"
    )
    if len(conversation) > 400:
        raise RuntimeError(
            "The staged encounter observation exceeds the mission note limit."
        )
    print(
        "Generating the medic's note and handoff from the camera review, selected frame, dialogue and mission history…",
        flush=True,
    )
    contact_note = record_note(
        client,
        {
            "consent": True,
            "objective": OBJECTIVE,
            "conversation_outcome": conversation,
            "source": "local_recording",
            "image_base64": still,
        },
    )
    write_json(output / "contact-note.json", contact_note)
    draft = post(
        client,
        ROBOT + "/brief",
        {"drill_consent": True, "observation": conversation, "image_base64": still},
    )
    # Exercise the medic's approval step only in this explicitly fictional run.
    handoff = post(client, ROBOT + "/brief/approve", {"draft_id": draft["draft_id"]})
    write_json(output / "handoff.json", handoff)

    print(
        "Finishing the simulation and verifying the saved after-action report…",
        flush=True,
    )
    review = finish_review(client, mission)
    write_json(output / "after-action.json", review)
    saved = client.get(ROBOT + "/drill/reports").raise_for_status().json()
    if (
        saved["after_action"] != review
        or not saved["finished"]
        or review["mission_id"] != mission
    ):
        raise RuntimeError("The completed report did not round-trip for this mission.")
    audit = audit_rehearsal(output)
    write_json(output / "exercise-checks.json", audit)
    if not audit["all_measured_checks_passed"]:
        failed = [name for name, passed in audit["checks"].items() if not passed]
        raise RuntimeError("Rehearsal evidence checks failed: " + ", ".join(failed))
    print(
        f"Verified {audit['measurements']['utc_milestones']} timed milestones in the completed {review['model']} review.",
        flush=True,
    )
    return review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--keep-open",
        action="store_true",
        help="Leave the simulator and its completed review open until Control-C.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path(".tools/mission-runs"),
        help="Parent for private per-run evidence directories.",
    )
    args = parser.parse_args()
    os.umask(0o077)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    output = (args.output_root / f"{stamp}-{secrets.token_hex(2)}").resolve()
    output.mkdir(mode=0o700, parents=True)
    password = secrets.token_urlsafe(12)
    with (
        tempfile.TemporaryDirectory(prefix="medbot-rehearsal-") as local,
        preview_fleet.open_listener() as listener,
    ):
        port = listener.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        inbox = preview_fleet.TerminalInbox()
        app = preview_fleet.preview_app(
            Path(local), password, port, services=True, terminal_inbox=inbox
        )
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False)
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()
        try:
            deadline = time.monotonic() + 45
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("The local simulator did not start.")
                time.sleep(0.05)
            print(
                f"Simulated fleet at {base}/ · Username: medic · Preview password: {password}",
                flush=True,
            )
            print(
                "Verification codes appear in this Terminal. All participants and camera images are simulated.",
                flush=True,
            )
            with httpx.Client(
                base_url=base, timeout=httpx.Timeout(300, connect=5), trust_env=False
            ) as client:
                authenticate(client, inbox, password)
                try:
                    rehearse(client, output)
                except (RuntimeError, httpx.HTTPError, PartnerError) as error:
                    if args.keep_open:
                        print(
                            f"Rehearsal incomplete ({error}). Evidence so far is in {output}. The simulator remains open at {base}/ for inspection. Control-C closes it.",
                            flush=True,
                        )
                        thread.join()
                    raise
            if args.keep_open:
                print(
                    f"Completed review: {base}/ · Cerber 01 → Activity. Control-C closes this simulator.",
                    flush=True,
                )
                thread.join()
        finally:
            server.should_exit = True
            thread.join(timeout=20)


if __name__ == "__main__":
    main()
