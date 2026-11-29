"""The rehearsal uploads complete synthetic replay bytes and keeps dialogue independent."""

import base64
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

script = Path(__file__).resolve().parents[1] / "scripts/review_rehearsal_clip.py"
spec = importlib.util.spec_from_file_location("review_rehearsal_clip", script)
assert spec and spec.loader
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)

VIDEO = b"\x1a\x45\xdf\xa3B\x82\x84webm" + bytes(range(255)) * 4
ARGS = {
    "mission_id": "a" * 32,
    "clip_id": "b" * 32,
    "recorded_at": "2026-11-29T02:30:00+01:00",
    "duration_ms": 9000,
}
FINDING = {
    "visual_summary": "A rendered figure comes into view near the wall.",
    "visible_posture": "lying_orientation_unclear",
    "uncertainties": ["The figure's face is not resolved."],
}


@pytest.mark.parametrize(
    "invalid",
    [
        {"visual_summary": "Unsupported label [V1]."},
        {"visual_summary": "x" * 181},
        {"uncertainties": ["Unsupported label [V1]."]},
    ],
)
async def test_complete_webm_review_with_independent_dialogue_and_validated_fallback(
    monkeypatch,
    invalid,
):
    transcript = "This line comes from the separate staged conversation."
    asked = []

    async def answer(payload, *, selected=None):
        parts = payload["contents"][0]["parts"]
        media = parts[0]["inlineData"]
        assert (
            media["mimeType"] == "video/webm"
            and base64.b64decode(media["data"]) == VIDEO
        )
        assert parts[0]["videoMetadata"] == {"fps": 5}
        assert transcript not in json.dumps(payload)
        asked.append(selected)
        if selected is None:
            return review.fleet_partners.GEMINI_MODEL, json.dumps(
                {**FINDING, **invalid}
            )
        return selected, json.dumps(FINDING)

    monkeypatch.setattr(
        review.fleet_partners, "_working_model", review.fleet_partners.GEMINI_MODEL
    )
    monkeypatch.setattr(review.fleet_partners, "_gemini_json", answer)
    result = await review.review_rehearsal_clip(
        VIDEO, **ARGS, scripted_transcript=transcript
    )
    assert asked == [None, review.fleet_partners.GEMINI_FALLBACK]
    assert result["model"] == review.fleet_partners.GEMINI_FALLBACK
    assert result["visual_summary"] == FINDING["visual_summary"]
    assert result["scripted_dialogue_summary"] == transcript
    assert result["sha256"] == hashlib.sha256(VIDEO).hexdigest()
    assert result["bytes"] == len(VIDEO) and result["duration_ms"] == 9000
    assert (
        result["recorded_at"] == "2026-11-29T01:30:00+00:00"
        and result["clip_id"] == ARGS["clip_id"]
    )


@pytest.mark.parametrize(
    ("video", "changes"),
    [
        (b"JPEG file", {}),
        (VIDEO, {"duration_ms": 0}),
        (VIDEO, {"recorded_at": "2026-11-29"}),
        (VIDEO, {"clip_id": "../other"}),
        (VIDEO, {"mission_id": ""}),
    ],
)
async def test_invalid_rehearsal_evidence_does_not_reach_provider(
    monkeypatch, video, changes
):
    async def unexpected(*args, **kwargs):
        pytest.fail("An invalid clip was sent to a provider.")

    monkeypatch.setattr(review.fleet_partners, "_gemini_json", unexpected)
    with pytest.raises(ValueError):
        await review.review_rehearsal_clip(video, **(ARGS | changes))
