"""A stream address with a password: the password is never in an error or a report."""

import traceback

import pytest

from assess.frames import read_frames

URL = "rtsp://viewer:hunter2@127.0.0.1:1/cam"  # port 1: nothing listens, the open fails at once


def test_a_failed_open_does_not_say_the_password():
    with pytest.raises(OSError) as caught:
        next(read_frames(URL, open_timeout_s=2, read_timeout_s=2))
    text = "".join(traceback.format_exception(caught.value))
    assert "hunter2" not in text  # before the fix FFmpeg's error carried the URL as given
    assert "rtsp://127.0.0.1:1/cam" in str(caught.value)
