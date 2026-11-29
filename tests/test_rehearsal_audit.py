"""Check that an independent exercise audit cannot overwrite the model's assessment."""

import hashlib
import importlib
import json
import wave
from pathlib import Path


def test_audit_detects_a_same_length_clip_substitution(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    runner = importlib.import_module("rehearse_fleet_mission")
    mission = {"mission_id": "mission-id"}
    at = "2026-11-29T01:00:00Z"
    target = {"id": "marker", "type": "sim_person", "x": 1, "y": 1}
    incident = {"id": "reported-person"}
    clip = {"clip_id": "clip-id", "bytes": 5}
    source = "synthetic_camera_replay"
    capture = {"kind": source, "frame_count": 5, "video_duration_s": 1}
    dialogue = {
        **mission,
        "incident_id": incident["id"],
        "source": "simulated_checkin",
        "tts_provider": "Gradium",
        "transcript_source": "Gradium ASR",
        "robot_question": "Can you hear?",
        "participant_reply": "Yes.",
        "participant_script": "Yes.",
    }
    note = {"id": 1, "status": "ready", "summary": "Started.", "created_at": at}
    contact = {
        **note,
        "id": 2,
        "frame_source": "local_recording",
        "conversation_outcome": "Yes. Figure visible.",
    }
    handoff = {**mission, "status": "approved", "summary": "Contact established."}
    verdict = {"status": "partly_met", "assessment": "Orientation remains uncertain."}
    body = b"video"
    stage_names = [
        "mission_started",
        "robot_verified",
        "reference_requested",
        "reference_returned",
        "mission_note_saved",
        "simulated_search_started",
        "incident_created",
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
    ]
    links = {
        "incident_created": "marker",
        "camera_clip_saved": clip["clip_id"],
        **dict.fromkeys(
            (
                "simulated_person_reported",
                "voice_output",
                "voice_input",
                "exercise_dialogue",
            ),
            incident["id"],
        ),
    }
    timeline = [
        {"kind": k, "captured_at": at, "correlation_id": links.get(k)}
        for k in stage_names
    ]
    next(e for e in timeline if e["kind"] == "camera_clip_saved").update(
        duration_ms=1000, frame_count=5
    )
    next(e for e in timeline if e["kind"] == "simulated_arrived").update(x=0, y=1)
    counts = {kind: stage_names.count(kind) for kind in stage_names}
    evidence = {
        "T1": {"transport": "simulated", "counts": counts},
        "T2": {"events": timeline, "timezone": "UTC"},
        "C1": {"status": "queried", "counts_match_local": True, "counts": counts},
        "H1": {"summary": handoff["summary"]},
        "N1": {"note_id": 1, "created_at": at},
        "N2": {
            "note_id": 2,
            "created_at": at,
            "operator_reported_conversation_outcome": contact["conversation_outcome"],
        },
    }
    exports = {
        "mission": {**mission, "simulated": True, "objective": "Stage a contact."},
        "after-action": {
            **mission,
            "evidence": evidence,
            "model": "review-model",
            "outcome": verdict,
        },
        "encounter": {
            **mission,
            "reported_incident": incident,
            "clip": clip,
            "approach": {"distance_to_person_m": 1},
            "transcript": dialogue,
        },
        "encounter-track": {
            **mission,
            "person_tag": target,
            "reported_incident": incident,
            "samples": [{"pose": {"x": 0, "y": 1}}],
        },
        "clip-receipt": {"clip": clip, "capture": capture},
        "full-video-review": {
            **mission,
            **clip,
            "model": "visual-model",
            "source": source,
            "duration_ms": 1000,
            "sha256": hashlib.sha256(body).hexdigest(),
            "visual_summary": "Figure visible.",
            "scripted_dialogue_summary": "Yes.",
        },
        "dialogue": dialogue,
        "handoff": handoff,
        "opening-note": note,
        "contact-note": contact,
    }
    for name, record in exports.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(record))
    with wave.open(str(tmp_path / "check-in.wav"), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x01\x00" * 16000)
    media = tmp_path / "robot-camera.webm"
    media.write_bytes(body)
    assert runner.audit_rehearsal(tmp_path)["all_measured_checks_passed"]
    media.write_bytes(body[::-1])
    audit = runner.audit_rehearsal(tmp_path)
    assert not audit["all_measured_checks_passed"]
    assert [key for key, passed in audit["checks"].items() if not passed] == [
        "recording_matches_full_video_review"
    ]
    assert audit["original_model_verdict"] == {"model": "review-model", **verdict}
