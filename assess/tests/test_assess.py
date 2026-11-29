import json

import pytest

from assess.assess import answer_schema, assess, build_images, build_prompt, check, extract_json
from assess.providers.base import ProviderError
from assess.schema import FINDING_NAMES, Transcript
from conftest import CannedProvider


def answer(**changes) -> dict:
    """A full, well-formed model answer. Tests change the part they are about."""
    base = {
        "seen": [{"image": "img1", "text": "A man lies on his back, eyes closed."}, {"image": "img2", "text": "The same man, not moved."}],
        "conscious": {"value": "no", "confidence": "medium", "images": ["img1"], "transcript_quote": None, "reason": "Eyes closed, no movement."},
        "responds": {"value": "cannot_tell", "confidence": None, "images": [], "transcript_quote": None, "reason": "No transcript."},
        "breathing_visible": {"value": "cannot_tell", "confidence": None, "images": [], "transcript_quote": None, "reason": "No change seen."},
        "bleeding_or_injuries": {"value": "no", "confidence": "low", "images": ["img1", "img2"], "transcript_quote": None, "reason": "No blood seen."},
        "position": {"value": "lying", "confidence": "high", "images": ["img1", "img2"], "transcript_quote": None, "reason": "On their back on the floor."},
        "trapped": {"value": "no", "confidence": "medium", "images": ["img2"], "transcript_quote": None, "reason": "Nothing lies on the person."},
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


def test_the_summary_is_built_from_the_checked_findings_not_from_the_model(evidence):
    raw = answer(conscious={"value": "yes", "confidence": "high", "images": ["img7"], "transcript_quote": None, "reason": "Looks awake."})
    raw["summary"] = "The person is awake and breathing normally."
    result = assess(evidence, None, CannedProvider(json.dumps(raw)))
    assert "awake" not in result.summary and "breathing normally" not in result.summary
    assert "Conscious: cannot tell" in result.summary
    assert "Position: lying (high confidence)" in result.summary
    assert "Breathing seen: cannot tell" in result.summary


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
    assert findings.conscious.reason == ""  # the model's reason does not stay next to a value it no longer supports
    assert any("no valid source" in n and "Looks awake" in n for n in notes)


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


def test_breathing_is_never_no(evidence):
    no = {"value": "no", "confidence": "high", "images": ["img1", "img2"], "transcript_quote": None, "reason": "No movement."}
    findings, notes = check(answer(breathing_visible=no), evidence, None)
    assert findings.breathing_visible.value == "cannot_tell" and findings.breathing_visible.confidence is None
    assert any("not seen is not the same as absent" in n for n in notes)
    assert "no" not in answer_schema(["img1"])["properties"]["breathing_visible"]["properties"]["value"]["enum"]


def test_what_the_model_saw_is_kept_per_picture_and_unknown_pictures_are_dropped(evidence):
    raw = answer()
    raw["seen"].append({"image": "img9", "text": "A picture nobody sent."})
    findings, _ = check(raw, evidence, None)
    assert [s.image for s in findings.seen] == ["img1", "img2"]
    assert "eyes closed" in findings.seen[0].text


def test_a_transcript_quote_must_be_in_the_transcript(evidence):
    transcript = Transcript(qa=[{"question": "Can you hear me?", "answer": "Yes, I can hear you."}])
    good = {"value": "yes", "confidence": "high", "images": [], "transcript_quote": "yes, I can hear you", "reason": "Answers the question."}
    findings, notes = check(answer(responds=good, conscious={"value": "yes", "confidence": "medium", "images": ["img1"], "transcript_quote": None, "reason": "Eyes open."}), evidence, transcript)
    assert findings.responds.value == "yes" and findings.responds.transcript_quote and notes == []

    made_up = {**good, "transcript_quote": "My arm is bleeding"}
    findings, notes = check(answer(responds=made_up), evidence, transcript)
    assert findings.responds.value == "cannot_tell"
    assert any("not in the transcript" in n and "My arm is bleeding" in n for n in notes)


def test_a_quote_may_join_a_question_and_its_own_answer_but_not_add_a_sentence(evidence):
    transcript = Transcript(qa=[{"question": "Can you hear me?", "answer": "Yes, I can hear you. My left leg hurts."}])
    eyes = {"value": "yes", "confidence": "medium", "images": ["img1"], "transcript_quote": None, "reason": "Eyes open."}
    for quote in ("A: Yes, I can hear you. A: My left leg hurts.", "Q: Can you hear me? A: Yes, I can hear you."):
        joined = {"value": "yes", "confidence": "high", "images": [], "transcript_quote": quote, "reason": "x"}
        findings, notes = check(answer(responds=joined, conscious=eyes), evidence, transcript)
        assert findings.responds.value == "yes" and notes == [], quote
    padded = {"value": "yes", "confidence": "high", "images": [], "transcript_quote": "Yes, I can hear you. I feel fine.", "reason": "x"}
    findings, _ = check(answer(responds=padded), evidence, transcript)
    assert findings.responds.value == "cannot_tell"


def quote_kept(transcript, quote, evidence) -> bool:
    item = {"value": "yes", "confidence": "high", "images": [], "transcript_quote": quote, "reason": "x"}
    findings, _ = check(answer(bleeding_or_injuries=item), evidence, transcript)
    return findings.bleeding_or_injuries.transcript_quote is not None


def test_a_quote_cannot_join_words_from_two_questions(evidence):
    # "Are you bleeding?" was answered "No"; the "Yes" belongs to another question.
    transcript = Transcript(qa=[{"question": "Are you bleeding?", "answer": "No."}, {"question": "Can you move your hand?", "answer": "Yes."}])
    assert not quote_kept(transcript, "Are you bleeding? Yes.", evidence)
    assert quote_kept(transcript, "Are you bleeding? No.", evidence)


def test_a_quote_cannot_leave_out_words_or_match_inside_a_word(evidence):
    transcript = Transcript(text="I am not bleeding. My arm is scratched.")
    assert not quote_kept(transcript, "I am bleeding", evidence)  # the "not" was left out
    assert not quote_kept(transcript, "arm is scratch", evidence)  # part of a word
    assert not quote_kept(transcript, "I am not bleeding. My leg is scratched.", evidence)
    assert quote_kept(transcript, "i am NOT bleeding... my arm is scratched", evidence)  # case and punctuation do not count


def test_a_plain_text_interview_with_q_and_a_marks_is_quoted_by_its_words(evidence):
    transcript = Transcript(text="Q: Are you bleeding?\nA: No.\nQ: Can you move your hand?\nA: Yes.")
    assert quote_kept(transcript, "Q: Are you bleeding? A: No.", evidence)
    assert not quote_kept(transcript, "Are you bleeding? Yes.", evidence)


def test_an_unanswered_question_can_be_quoted_as_the_source(evidence):
    transcript = Transcript(qa=[{"question": "Can you hear me?", "answer": ""}])
    silent = {"value": "no", "confidence": "medium", "images": [], "transcript_quote": "Can you hear me?", "reason": "No answer to the question."}
    findings, notes = check(answer(responds=silent), evidence, transcript)
    assert findings.responds.value == "no" and notes == []


def test_findings_that_disagree_are_flagged_not_changed(evidence):
    transcript = Transcript(qa=[{"question": "Can you hear me?", "answer": "Yes."}])
    talks = {"value": "yes", "confidence": "high", "images": [], "transcript_quote": "Yes.", "reason": "Answers."}
    findings, notes = check(answer(responds=talks), evidence, transcript)  # the canned answer has conscious: no
    assert findings.conscious.value == "no" and findings.responds.value == "yes"
    assert any("disagree" in n for n in notes)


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
    assert set(schema["required"]) == {"seen", *FINDING_NAMES}
    assert "summary" not in schema["properties"]
    assert list(schema["properties"])[0] == "seen"  # described before judged
    assert list(schema["properties"]["conscious"]["properties"])[0] == "reason"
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
