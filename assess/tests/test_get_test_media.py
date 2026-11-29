"""scripts/get-test-media.sh writes only regular files inside its own media folder."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "get-test-media.sh"
NAME = "save-a-life-cymru.webm"  # the first file the script fetches

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("shasum") is None, reason="needs bash and shasum")


def run(media: Path, tmp_path: Path) -> subprocess.CompletedProcess:
    """The script with a stand-in curl that writes junk where -o points: no network."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    curl = bin_dir / "curl"
    curl.write_text('#!/bin/sh\nwhile [ "$#" -gt 0 ]; do [ "$1" = "-o" ] && { echo junk > "$2"; shift; }; shift; done\n')
    curl.chmod(0o755)
    env = {**os.environ, "TEST_MEDIA_DIR": str(media), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)


def test_a_symlink_in_the_media_folder_is_not_written_through(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n")
    media = tmp_path / "media"
    media.mkdir()
    (media / NAME).symlink_to(victim)
    result = run(media, tmp_path)
    assert result.returncode != 0 and "symlink" in result.stderr
    assert victim.read_text() == "keep me\n"  # before the fix curl -o wrote through the link


def test_a_media_folder_that_is_a_symlink_is_refused(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "media").symlink_to(elsewhere)
    result = run(tmp_path / "media", tmp_path)
    assert result.returncode != 0 and "symlink" in result.stderr
    assert list(elsewhere.iterdir()) == []


def test_a_download_with_a_wrong_checksum_leaves_nothing_behind(tmp_path):
    media = tmp_path / "media"
    result = run(media, tmp_path)
    assert result.returncode != 0 and "wrong checksum" in result.stderr
    assert list(media.iterdir()) == []  # no half file under the real name, no temporary file
