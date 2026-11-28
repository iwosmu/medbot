"""A report or a transcript cannot make assess read a file it should not."""

import json

import pytest
from PIL import Image

from assess import report, transcript


def test_a_report_cannot_name_a_picture_outside_its_folder(tmp_path):
    # These pictures go to the model; with gemini they leave the machine.
    secret = tmp_path / "private.jpg"
    Image.new("RGB", (8, 8)).save(secret)
    out = tmp_path / "report"
    out.mkdir()
    ref = {"id": "img1", "file": "../private.jpg", "frame_index": 0, "time_s": 0.0, "width": 8, "height": 8, "person": None}
    with pytest.raises(ValueError, match="inside"):
        report.load_evidence(out, {"evidence": [ref]})


def test_a_report_picture_in_its_folder_is_read(tmp_path):
    (tmp_path / "images").mkdir()
    Image.new("RGB", (8, 8)).save(tmp_path / "images" / "f000001.jpg")
    ref = {"id": "img1", "file": "images/f000001.jpg", "frame_index": 1, "time_s": 0.1, "width": 8, "height": 8, "person": None}
    assert len(report.load_evidence(tmp_path, {"evidence": [ref]})) == 1


def test_a_transcript_is_json_or_text_only(tmp_path):
    (tmp_path / "t.json").write_text(json.dumps({"text": "hello"}))
    assert transcript.load(tmp_path / "t.json").text == "hello"
    (tmp_path / "t.txt").write_text("hello")
    assert transcript.load(tmp_path / "t.txt").text == "hello"
    (tmp_path / "id_ed25519").write_text("a key")
    with pytest.raises(ValueError, match="expected"):
        transcript.load(tmp_path / "id_ed25519")
