import json

import pytest

from assess import transcript


def test_plain_text_file(tmp_path):
    p = tmp_path / "t.txt"
    p.write_text("Robot: Can you hear me?\nPerson: Yes, my leg is stuck.", encoding="utf-8")
    t = transcript.load(p)
    assert "leg is stuck" in t.text and t.qa == []


def test_json_with_text_and_pairs(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"text": "notes", "qa": [{"question": "Can you hear me?", "answer": "Yes"}]}), encoding="utf-8")
    t = transcript.load(p)
    assert t.text == "notes" and t.qa[0].answer == "Yes"


def test_json_list_of_pairs_in_loose_shapes():
    t = transcript.from_data([["Can you hear me?", "Yes"], {"q": "Where does it hurt?", "a": "My leg"}, {"question": "Can you move?", "answer": None}])
    assert [p.answer for p in t.qa] == ["Yes", "My leg", ""]


def test_other_key_for_the_pair_list():
    assert transcript.from_data({"turns": [{"question": "A?", "answer": "B"}]}).qa[0].question == "A?"


def test_something_else_is_refused():
    with pytest.raises(ValueError):
        transcript.from_data(42)
    with pytest.raises(ValueError):
        transcript.from_data([{"speaker": "x"}])
