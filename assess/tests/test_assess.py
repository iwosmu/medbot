import json

import pytest

from assess.assess import answer_schema, assess, build_images, build_prompt, check, extract_json
from assess.providers.base import ProviderError
from assess.schema import FINDING_NAMES, Transcript
from conftest import CannedProvider


def answer(**changes) -> dict:
    """A full, well-formed model answer. Tests change the part they are about."""
    base = {
        "conscious": {"value": "no", "confidence": "medium", "images": ["img1"], "transcript_quote": None, "reason": "Eyes closed, no movement."},
        "responds": {"value": "cannot_tell", "confidence": None, "images": [], "transcript_quote": None, "reason": "No transcript."},
        "breathing_visible": {"value": "cannot_tell", "confidence": None, "images": [], "transcript_quote": None, "reason": "No change seen."},
        "bleeding_or_injuries": {"value": "no", "confidence": "low", "images": ["img1", "img2"], "transcript_quote": None, "reason": "No blood seen."},
        "position": {"value": "lying", "confidence": "high", "images": ["img1", "img2"], "transcript_quote": None, "reason": "On their back on the floor."},
        "trapped": {"value": "no", "confidence": "medium", "images": ["img2"], "transcript_quote": None, "reason": "Nothing lies on the person."},
        "summary": "A person lies on their back on the floor with eyes closed.",
    }
    base.update(changes)
    return base


def test_a_good_answer_passes_unchanged(evidence):
    result = assess(evidence, None, CannedProvider(json.dumps(answer())))
    assert result.error is None and result.notes == []
    assert result.position.value == "lying" and result.position.confidence == "high"
    assert result.position.images == ["img1", "img2"]
    assert result.model.provider == "test"
    assert [i.id for i in result.images] == ["img1", "img2"]
    assert result.images[0].file == "images/f000010.jpg"
    assert result.transcript_given is False
    assert "does not replace" in result.disclaimer


def test_an_answer_that_is_not_json_gives_cannot_tell_everywhere_and_an_error(evidence):
    result = assess(evidence, None, CannedProvider("I am sorry, I cannot help with that."))
    assert result.error and "could not be used" in result.error
    for name in FINDING_NAMES:
        assert getattr(result, name).value == "cannot_tell"
    assert result.summary == ""
    assert "I am sorry" in result.notes[0]


def test_json_inside_a_code_fence_and_words_is_found():
    text = "Here is my answer:\n```json\n" + json.dumps(answer()) + "\n```\nI hope this helps {really}."
    assert extract_json(text)["position"]["value"] == "lying"
    with pytest.raises(ValueError):
        extract_json("no braces here")


def test_image_ids_that_were_not_given_are_removed(evidence):
    raw = answer(position={"value": "lying", "confidence": "high", "images": ["img1", "img9"], "transcript_quote": None, "reason": "x"})
    findings, notes = check(raw, evidence, None)
    assert findings.position.images == ["img1"]
    assert any("img9" in n for n in notes)


def test_a_finding_with_no_valid_source_becomes_cannot_tell(evidence):
    raw = answer(conscious={"value": "yes", "confidence": "high", "images": ["img7"], "transcript_quote": None, "reason": "Looks awake."})
    findings, notes = check(raw, evidence, None)
    assert findings.conscious.value == "cannot_tell" and findings.conscious.confidence is None
    assert any("no valid source" in n for n in notes)


def test_a_value_outside_the_list_becomes_cannot_tell(evidence):
    raw = answer(position={"value": "kneeling", "confidence": "high", "images": ["img1"], "transcript_quote": None, "reason": "x"})
    findings, notes = check(raw, evidence, None)
    assert findings.position.value == "cannot_tell"
    assert any("not allowed" in n for n in notes)


def test_a_missing_finding_becomes_cannot_tell(evidence):
    raw = answer()
    del raw["trapped"]
    findings, notes = check(raw, evidence, None)
    assert findings.trapped.value == "cannot_tell"
    assert any(n.startswith("trapped: missing") for n in notes)


def test_breathing_needs_two_moments_in_time(evidence):
    one = {"value": "yes", "confidence": "high", "images": ["img1"], "transcript_quote": None, "reason": "Chest looks raised."}
    findings, notes = check(answer(breathing_visible=one), evidence, None)
    assert findings.breathing_visible.value == "cannot_tell"
    assert any("two moments" in n for n in notes)

    two = {**one, "images": ["img1", "img2"]}
    findings, notes = check(answer(breathing_visible=two), evidence, None)
    assert findings.breathing_visible.value == "yes" and notes == []


def test_breathing_from_a_single_picture_run_is_cannot_tell(evidence):
    one = {"value": "no", "confidence": "high", "images": ["img1"], "transcript_quote": None, "reason": "No movement."}
    findings, _ = check(answer(breathing_visible=one), evidence[:1], None)
    assert findings.breathing_visible.value == "cannot_tell"


def test_a_transcript_quote_must_be_in_the_transcript(evidence):
    transcript = Transcript(qa=[{"question": "Can you hear me?", "answer": "Yes, I can hear you."}])
    good = {"value": "yes", "confidence": "high", "images": [], "transcript_quote": "yes, I can hear you", "reason": "Answers the question."}
    findings, notes = check(answer(responds=good), evidence, transcript)
    assert findings.responds.value == "yes" and findings.responds.transcript_quote and notes == []

    made_up = {**good, "transcript_quote": "My arm is bleeding"}
    findings, notes = check(answer(responds=made_up), evidence, transcript)
    assert findings.responds.value == "cannot_tell"
    assert any("not in the transcript" in n for n in notes)


def test_a_quote_with_no_transcript_is_removed(evidence):
    quoted = {"value": "yes", "confidence": "high", "images": [], "transcript_quote": "I am fine", "reason": "x"}
    findings, _ = check(answer(responds=quoted), evidence, None)
    assert findings.responds.value == "cannot_tell"


def test_a_missing_confidence_becomes_low_and_is_noted(evidence):
    raw = answer(position={"value": "lying", "confidence": "certain", "images": ["img1"], "transcript_quote": None, "reason": "x"})
    findings, notes = check(raw, evidence, None)
    assert findings.position.confidence == "low"
    assert any("confidence" in n for n in notes)


def test_the_prompt_names_the_pictures_and_carries_the_transcript(evidence):
    transcript = Transcript(text="He says his leg is stuck.")
    prompt = build_prompt(evidence, transcript)
    assert "img1, img2" in prompt and "leg is stuck" in prompt
    assert "no interview transcript" in build_prompt(evidence, None)
    assert "breathing cannot be seen" in build_prompt(evidence[:1], None)


def test_the_model_gets_each_whole_frame_and_a_close_up_of_a_small_person(evidence, person_image):
    images = build_images(evidence)
    assert [i.label.split(",")[0] for i in images] == ["img1", "img2"]  # the box fills the frame: no close-up
    from assess.assess import Evidence
    from assess.find import Box

    small = Evidence(id="img1", image=person_image, frame_index=1, time_s=0.5, person=Box(10, 10, 110, 110, 0.9))
    images = build_images([small])
    assert len(images) == 2 and "close-up" in images[1].label
    assert max(images[0].image.size) <= 1024


def test_the_answer_schema_allows_only_the_given_ids_and_requires_every_key():
    schema = answer_schema(["img1", "img2"])
    assert set(schema["required"]) == {*FINDING_NAMES, "summary"}
    assert schema["properties"]["position"]["properties"]["images"]["items"]["enum"] == ["img1", "img2"]
    for name in FINDING_NAMES:
        assert "cannot_tell" in schema["properties"][name]["properties"]["value"]["enum"]
    assert "lying" in schema["properties"]["position"]["properties"]["value"]["enum"]


def test_the_provider_gets_the_schema_and_the_images(evidence):
    provider = CannedProvider(json.dumps(answer()))
    assess(evidence, Transcript(text="hello"), provider)
    call = provider.calls[0]
    assert call["schema"]["additionalProperties"] is False
    assert len(call["images"]) == 2
    assert "cannot_tell" in call["system"]


def test_a_model_that_cannot_run_raises_and_no_pictures_is_an_error(evidence):
    class Broken(CannedProvider):
        def answer(self, **_):
            raise ProviderError("model not loaded")

    with pytest.raises(ProviderError):
        assess(evidence, None, Broken(""))
    with pytest.raises(ValueError):
        assess([], None, CannedProvider("{}"))
