"""The robot camera's password (Aikido 1241658518).

medbot: --camera-pass-file / MEDBOT_CAMERA_PASS_FILE, the default path /medbot, --camera-insecure.
The robot side: onboard/robot-mediamtx-paths.yml and onboard/robot-camera-auth.sh, run here with
stand-ins for sudo, timeout and MediaMTX.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
import yaml

from medbot import video
from medbot.__main__ import CAMERA_PASS_ENV, camera_url

ROOT = Path(__file__).resolve().parents[1]
ONBOARD = ROOT / "onboard"
PASSWORD = "not-a-real-camera-password-0123"  # fake, for these tests only


def options(**given) -> argparse.Namespace:
    base = dict(camera="rtsp://{host}:8554/medbot", host="192.168.2.1", camera_pass_file=None, camera_insecure=False)
    return argparse.Namespace(**(base | given))


@pytest.fixture
def pass_file(tmp_path) -> Path:
    f = tmp_path / "camera.pass"
    f.write_text(PASSWORD + "\n")
    return f


# --- medbot -----------------------------------------------------------------------------------


def test_the_default_camera_is_the_robots_path_with_a_password(pass_file):
    by_flag = camera_url(options(camera_pass_file=str(pass_file)), env={})
    by_env = camera_url(options(), env={CAMERA_PASS_ENV: str(pass_file)})
    assert by_flag == by_env == f"rtsp://medbot:{PASSWORD}@192.168.2.1:8554/medbot"


def test_a_camera_beyond_this_laptop_without_a_password_is_refused():
    with pytest.raises(ValueError, match="--camera-pass-file FILE or MEDBOT_CAMERA_PASS_FILE") as e:
        camera_url(options(), env={})
    assert "--camera-insecure" in str(e.value) and "rtsp://192.168.2.1:8554/medbot" in str(e.value)
    with pytest.raises(ValueError, match="no password"):
        camera_url(options(camera="rtsp://100.64.1.5:8554/test"), env={})
    with pytest.raises(ValueError, match="no password"):  # a user alone is no password
        camera_url(options(camera="rtsp://medbot@100.64.1.5:8554/medbot"), env={})
    assert camera_url(options(camera_insecure=True), env={}) == "rtsp://192.168.2.1:8554/medbot"


@pytest.mark.parametrize("camera", ["rtsp://127.0.0.1:8554/fake", "rtsp://localhost:8554/fake", "rtsp://[::1]:8554/fake",
                                    "rtsp://cam:pw-in-url@192.168.2.1:8554/medbot", "/tmp/a-picture.jpg"])  # fmt: skip
def test_the_stand_in_and_an_address_with_its_own_password_need_nothing(camera):
    assert camera_url(options(camera=camera), env={}) == camera


def test_the_password_file_and_its_mistakes(pass_file, tmp_path):
    with pytest.raises(ValueError, match="choose one"):
        camera_url(options(camera_pass_file=str(pass_file), camera_insecure=True), env={})
    with pytest.raises(ValueError, match="take the user and password out of --camera"):
        camera_url(options(camera="rtsp://cam:pw@192.168.2.1:8554/medbot"), env={CAMERA_PASS_ENV: str(pass_file)})
    with pytest.raises(ValueError, match="needs an rtsp"):
        camera_url(options(camera="/tmp/a-picture.jpg", camera_pass_file=str(pass_file)), env={})
    with pytest.raises(ValueError, match="the camera password \\(MEDBOT_CAMERA_PASS_FILE\\)"):
        camera_url(options(), env={CAMERA_PASS_ENV: str(tmp_path / "missing")})
    (tmp_path / "empty").write_text("\n")
    with pytest.raises(ValueError, match="is empty"):
        camera_url(options(camera_pass_file=str(tmp_path / "empty")), env={})


def test_a_password_with_url_characters_is_quoted(tmp_path):
    odd = "p@ss:w/rd?#%"
    (tmp_path / "odd").write_text(odd)
    url = camera_url(options(camera_pass_file=str(tmp_path / "odd")), env={})
    parts = urlsplit(url)
    assert parts.hostname == "192.168.2.1" and parts.port == 8554 and parts.path == "/medbot"
    assert parts.username == "medbot" and unquote(parts.password) == odd


def test_the_password_goes_to_mediamtx_in_its_environment_never_in_argv_or_the_log(monkeypatch, caplog, pass_file):
    seen = {}

    class Started:
        def poll(self):
            return 0

    def popen(args, env):
        seen.update(args=args, env=env)
        return Started()

    monkeypatch.setattr(video, "MEDIAMTX", Path(sys.executable))  # a program that exists
    monkeypatch.setattr(video.subprocess, "Popen", popen)
    v = video.Video(camera_url(options(camera_pass_file=str(pass_file)), env={}))
    with caplog.at_level(logging.INFO, logger="medbot.video"):
        v.start()
    assert PASSWORD not in " ".join(seen["args"])
    assert PASSWORD in seen["env"]["MTX_PATHS_CAM_SOURCE"]
    assert PASSWORD not in caplog.text and "rtsp://192.168.2.1:8554/medbot" in caplog.text


def test_the_medbot_command_refuses_the_robots_camera_without_a_password(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != CAMERA_PASS_ENV} | {"MEDBOT_DATA_DIR": str(tmp_path)}
    r = subprocess.run([sys.executable, "-m", "medbot", "--direct-insecure", "--no-video", "--port", "18491"],
                       env=env, capture_output=True, text=True, timeout=60, check=False)  # fmt: skip
    assert r.returncode == 2 and "--camera-pass-file FILE or MEDBOT_CAMERA_PASS_FILE" in r.stderr


# --- the robot's MediaMTX ---------------------------------------------------------------------

LOOPBACK = ["127.0.0.1/32", "::1/128"]
VENDOR = """logLevel: info
rtspAddress: :8554
paths:
  all:
    source: publisher
# the vendor's last key
hlsAddress: :8888
"""


def test_the_robots_paths_keep_the_camera_on_loopback_and_give_medbot_a_password():
    paths = yaml.safe_load((ONBOARD / "robot-mediamtx-paths.yml").read_text())["paths"]
    assert paths["test"] == {"publishIPs": LOOPBACK, "readIPs": LOOPBACK}
    assert paths["all_others"] == {"publishIPs": LOOPBACK, "readIPs": LOOPBACK}
    assert paths["medbot"] == {"source": "rtsp://127.0.0.1:8554/test", "sourceOnDemand": True, "readUser": "medbot", "readPass": "CAMERA_PASSWORD"}


def robot(tmp_path: Path, mediamtx_says: str, mediamtx_exit: int = 1) -> tuple[Path, dict]:
    """A stand-in motion computer: ~/rtsp_stream with the vendor's file and a MediaMTX that says one line."""
    rtsp = tmp_path / "rtsp_stream"
    rtsp.mkdir()
    (rtsp / "mediamtx.yml").write_text(VENDOR)
    (rtsp / "mediamtx").write_text(f"#!/bin/sh\necho '{mediamtx_says}'\nexit {mediamtx_exit}\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "sudo").write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/sudo.log\n')
    (bin_ / "timeout").write_text('#!/bin/sh\nshift\nexec "$@"\n')
    for f in [rtsp / "mediamtx", bin_ / "sudo", bin_ / "timeout"]:
        f.chmod(0o755)
    return rtsp, {**os.environ, "RTSP_DIR": str(rtsp), "PATH": f"{bin_}:{os.environ['PATH']}"}


def install(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", str(ONBOARD / "robot-camera-auth.sh"), *args], env=env, capture_output=True, text=True, timeout=30, check=False)


def test_the_install_script_puts_the_paths_in_backs_up_restarts_and_stops_the_senders(tmp_path, pass_file):
    rtsp, env = robot(tmp_path, "ERR: listen tcp :8554: bind: address already in use")
    r = install(env, str(pass_file))
    assert r.returncode == 0, r.stderr
    conf = yaml.safe_load((rtsp / "mediamtx.yml").read_text())
    assert conf["logLevel"] == "info" and conf["hlsAddress"] == ":8888"  # the vendor's other keys stay
    assert set(conf["paths"]) == {"test", "medbot", "all_others"} and conf["paths"]["medbot"]["readPass"] == PASSWORD
    backups = list(rtsp.glob("mediamtx.yml.medbot-bak-*"))
    assert len(backups) == 1 and backups[0].read_text() == VENDOR
    assert (tmp_path / "sudo.log").read_text().splitlines() == ["systemctl restart rtsp_stream.service", "pkill -x gst-launch-1.0"]
    assert PASSWORD not in r.stdout + r.stderr

    r = install(env, "--restore")
    assert r.returncode == 0, r.stderr
    assert (rtsp / "mediamtx.yml").read_text() == VENDOR


def test_the_install_script_puts_the_old_file_back_when_mediamtx_refuses_the_new_one(tmp_path, pass_file):
    rtsp, env = robot(tmp_path, "ERR: json: cannot unmarshal string")
    r = install(env, str(pass_file))
    assert r.returncode == 1 and "MediaMTX refused the new file" in r.stderr
    assert (rtsp / "mediamtx.yml").read_text() == VENDOR
    assert not (tmp_path / "sudo.log").exists()  # nothing restarted


def test_the_install_script_refuses_a_weak_password(tmp_path):
    rtsp, env = robot(tmp_path, "ERR: listen tcp :8554: bind: address already in use")
    (tmp_path / "weak").write_text("short\n")
    r = install(env, str(tmp_path / "weak"))
    assert r.returncode == 1 and "16 or more" in r.stderr and (rtsp / "mediamtx.yml").read_text() == VENDOR
