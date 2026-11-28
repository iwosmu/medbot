import json

import pytest
from pydantic import ValidationError

from assess.schema import CANNOT_TELL, FINDING_NAMES, Assessment, Findings, PostureFinding, Transcript, YesNoFinding


def test_cannot_tell_is_the_default_for_every_finding():
    findings = Findings()
    for name in FINDING_NAMES:
        assert getattr(findings, name).value == CANNOT_TELL
        assert getattr(findings, name).confidence is None


def test_cannot_tell_is_a_valid_value_for_every_finding():
    for name in FINDING_NAMES:
        Findings.model_validate({name: {"value": "cannot_tell"}})


def test_values_outside_the_list_are_refused():
    with pytest.raises(ValidationError):
        YesNoFinding(value="probably")
    with pytest.raises(ValidationError):
        PostureFinding(value="yes")
    with pytest.raises(ValidationError):
        YesNoFinding(value="yes", confidence="very")


def test_breathing_has_no_no():
    from assess.schema import SeenFinding

    SeenFinding(value="yes")
    with pytest.raises(ValidationError):
        SeenFinding(value="no")


def test_position_takes_postures_and_trapped_is_its_own_finding():
    findings = Findings.model_validate({"position": {"value": "lying"}, "trapped": {"value": "yes"}})
    assert findings.position.value == "lying"
    assert findings.trapped.value == "yes"


def test_an_assessment_always_carries_the_disclaimer_and_round_trips_as_json():
    a = Assessment()
    assert "does not replace" in a.disclaimer
    again = Assessment.model_validate(json.loads(a.model_dump_json()))
    assert again == a


def test_transcript_as_text_joins_text_and_pairs():
    t = Transcript(text="He said his leg hurts.", qa=[{"question": "Can you hear me?", "answer": "Yes"}, {"question": "Can you move?", "answer": ""}])
    text = t.as_text()
    assert "leg hurts" in text and "Q: Can you hear me?\nA: Yes" in text and "(no answer)" in text
    assert Transcript().empty and not t.empty
