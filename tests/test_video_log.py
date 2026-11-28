"""The camera's address goes into medbot's log without its password."""

import logging
import sys

from medbot import video


def test_the_log_line_drops_the_password(monkeypatch, caplog, tmp_path):
    monkeypatch.setattr(video, "MEDIAMTX", __import__("pathlib").Path(sys.executable))  # a program that exists
    monkeypatch.setattr(video, "MEDIAMTX_CONFIG", tmp_path / "none.py")  # python exits at once on a missing file
    v = video.Video("rtsp://admin:hunter2@192.0.2.1:8554/test?token=camera-secret#private-marker")
    with caplog.at_level(logging.INFO, logger="medbot.video"):
        v.start()
    v.proc.wait(5)
    assert "hunter2" not in caplog.text  # before the fix the whole URL was logged
    assert "camera-secret" not in caplog.text and "private-marker" not in caplog.text
    assert "rtsp://192.0.2.1:8554/test" in caplog.text
