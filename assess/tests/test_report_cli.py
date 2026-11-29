import json

import pytest

from assess import cli, report
from assess.find import Box
from assess.schema import Transcript
from conftest import CannedProvider
from test_assess import answer


class EveryFramePerson:
    """A stand-in detector for tests of the report's plumbing: one fixed box from second 1 on. Tests only."""

    model_id = "test/fixed-box"
    revision = None
    device = "cpu"
    threshold = 0.5
    last_ms = 1.0

    def __init__(self):
        self.seen = 0

    def warm_up(self):
        pass

    def detect(self, image):
        self.seen += 1
        return [] if self.seen <= 2 else [Box(40.0, 60.0, 300.0, 220.0, 0.9)]


def test_public_source_drops_user_and_password():
    assert report.public_source("rtsp://viewer:hunter2@192.0.2.5:8554/cam?x=1") == "rtsp://192.0.2.5:8554/cam"
    assert report.public_source("rtsp://127.0.0.1:8554/phone") == "rtsp://127.0.0.1:8554/phone"
    assert report.public_source("media/clip.webm") == "media/clip.webm"


@pytest.mark.parametrize(
    "url",
    [
        "https://cdn.example/clip.mp4?token=hunter2",  # no user info: the query was kept before the fix
        "https://cdn.example/clip.mp4#hunter2",
        "https://u:hunter2@cdn.example/clip.mp4?sig=hunter2#hunter2",
        "rtsp://[2001:db8::1]:8554/cam?key=hunter2",
    ],
)
def test_public_source_drops_query_and_fragment(url):
    shown = report.public_source(url)
    assert "hunter2" not in shown and "?" not in shown and "#" not in shown
    assert shown.endswith(("/clip.mp4", "/cam"))


def test_a_url_urllib_cannot_read_is_not_written_down():
    assert report.public_source("rtsp://u:hunter2@[::1/cam") == "rtsp://(address not shown)"


def test_the_report_and_its_folder_name_hold_no_token(video, tmp_path, monkeypatch):
    # A file source has no query; read the real video, but write the report as if it came from a signed link.
    url = "https://cdn.example/clip.mp4?token=hunter2"
    real = report.read_frames
    monkeypatch.setattr(report, "read_frames", lambda source, **kw: real(str(video), **kw))
    out = tmp_path / "r"
    report.find(url, out, EveryFramePerson(), max_seconds=2)
    assert "hunter2" not in (out / "report.json").read_text()
    assert "hunter2" not in str(cli.default_out(url))


def test_find_writes_the_report_and_clean_source_images(video, tmp_path):
    out = tmp_path / "r"
    r = report.find(str(video), out, EveryFramePerson(), every_s=0.5, evidence_count=2)
    assert json.loads((out / "report.json").read_text()) == r
    assert r["find"]["frames_sampled"] == 8 and r["find"]["frames_with_person"] == 6
    assert r["frames"][0]["boxes"] == [] and r["frames"][0]["image"] is None
    assert r["frames"][2]["boxes"][0]["confidence"] == 0.9
    assert (out / r["frames"][2]["image"]).exists()
    assert [e["id"] for e in r["evidence"]] == ["img1", "img2"]
    for e in r["evidence"]:
        assert (out / e["file"]).exists() and (out / "boxes" / e["file"].split("/")[1]).exists()
        assert e["person"]["confidence"] == 0.9
    assert r["assessment"] is None and "find only" in r["assessment_note"]
    assert r["find"]["speed"]["detect_ms_median"] == 1.0


def test_keep_evidence_deletes_the_other_images(video, tmp_path):
    out = tmp_path / "r"
    r = report.find(str(video), out, EveryFramePerson(), every_s=0.5, evidence_count=2, keep="evidence")
    assert len(list((out / "images").iterdir())) == 2
    assert sum(1 for f in r["frames"] if f["image"]) == 2


def test_a_live_stream_needs_an_end(tmp_path):
    with pytest.raises(ValueError):
        report.find("rtsp://127.0.0.1:8554/phone", tmp_path, EveryFramePerson())


def test_add_assessment_writes_findings_that_point_at_the_saved_images(video, tmp_path):
    out = tmp_path / "r"
    r = report.find(str(video), out, EveryFramePerson(), every_s=0.5, evidence_count=2)
    result = report.add_assessment(out, r, CannedProvider(json.dumps(answer())), Transcript(text="He is quiet."))
    saved = report.read(out)
    assert result.position.value == "lying"
    assert saved["assessment"]["position"]["images"] == ["img1", "img2"]
    assert saved["assessment"]["images"][0]["file"] == r["evidence"][0]["file"]
    assert saved["transcript"]["text"] == "He is quiet." and saved["assessment_note"] is None


def test_no_provider_and_no_person_give_no_assessment_and_say_why(video, tmp_path):
    out = tmp_path / "r"
    r = report.find(str(video), out, EveryFramePerson(), every_s=0.5)
    assert report.add_assessment(out, r, None, None) is None
    assert "no model provider" in report.read(out)["assessment_note"]

    class Nobody(EveryFramePerson):
        def detect(self, image):
            return []

    out2 = tmp_path / "r2"
    r2 = report.find(str(video), out2, Nobody(), every_s=0.5)
    assert r2["evidence"] == []
    assert report.add_assessment(out2, r2, CannedProvider(json.dumps(answer())), None) is None
    assert "no person" in report.read(out2)["assessment_note"]


def test_cli_run_needs_a_provider_and_a_stream_needs_an_end(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["run", "x.mp4"])
    assert e.value.code == 2
    with pytest.raises(SystemExit) as e:
        cli.main(["find", "rtsp://127.0.0.1:8554/phone"])
    assert e.value.code == cli.EXIT_USAGE


def test_cli_reassess_with_a_provider_that_cannot_load_writes_no_assessment(video, tmp_path, monkeypatch, capsys):
    out = tmp_path / "r"
    report.find(str(video), out, EveryFramePerson(), every_s=0.5)

    def broken(name, model=None):
        raise cli.ProviderError("no such model here")

    monkeypatch.setattr(cli.providers, "get", broken)
    code = cli.main(["reassess", str(out), "--provider", "mlx"])
    saved = report.read(out)
    assert code == cli.EXIT_NOT_ASSESSED
    assert saved["assessment"] is None and "no such model here" in saved["assessment_note"]


def test_a_failed_reassess_keeps_the_earlier_assessment(video, tmp_path, monkeypatch, capsys):
    out = tmp_path / "r"
    r = report.find(str(video), out, EveryFramePerson(), every_s=0.5)
    report.add_assessment(out, r, CannedProvider(json.dumps(answer())), Transcript(text="first"))

    def broken(name, model=None):
        raise cli.ProviderError("no such model here")

    monkeypatch.setattr(cli.providers, "get", broken)
    assert cli.main(["reassess", str(out), "--provider", "mlx"]) == cli.EXIT_NOT_ASSESSED
    saved = report.read(out)
    assert saved["assessment"]["position"]["value"] == "lying"
    assert saved["transcript"]["text"] == "first"
    assert "earlier assessment was kept" in saved["assessment_note"] and "no such model here" in saved["assessment_note"]


def test_cli_reassess_prints_findings(video, tmp_path, monkeypatch, capsys):
    out = tmp_path / "r"
    report.find(str(video), out, EveryFramePerson(), every_s=0.5)
    monkeypatch.setattr(cli.providers, "get", lambda name, model=None: CannedProvider(json.dumps(answer())))
    assert cli.main(["reassess", str(out), "--provider", "mlx"]) == 0
    printed = capsys.readouterr().out
    assert "position" in printed and "lying (high)" in printed and "does not replace" in printed


def test_model_text_cannot_send_terminal_control_sequences(video, tmp_path, monkeypatch, capsys):
    out = tmp_path / "r"
    report.find(str(video), out, EveryFramePerson(), every_s=0.5)
    raw = answer()
    raw["seen"][0]["text"] = "fine\x1b[2J\x1b]0;owned\x07\rconscious yes"
    raw["position"]["reason"] = "lying\nconscious              yes (high)\u202e"
    monkeypatch.setattr(cli.providers, "get", lambda name, model=None: CannedProvider(json.dumps(raw)))
    assert cli.main(["reassess", str(out), "--provider", "mlx"]) == 0
    printed = capsys.readouterr().out
    assert "\x1b" not in printed and "\r" not in printed and "\x07" not in printed and "\u202e" not in printed
    assert "fine\\x1b[2J\\x1b]0;owned\\x07\\rconscious yes" in printed  # shown, not run
    assert "lying\\nconscious" in printed  # one finding stays on one line
    # The report keeps the model's text as it came: JSON escapes it there.
    assert json.loads((out / "report.json").read_text())["assessment"]["seen"][0]["text"].startswith("fine\x1b")


def test_default_report_directory_is_under_reports_and_has_no_credentials():
    out = cli.default_out("rtsp://viewer:hunter2@192.0.2.5:8554/phone")
    assert out.parts[0] == "reports" and "hunter2" not in str(out) and "phone" in str(out)
