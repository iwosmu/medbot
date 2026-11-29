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
    """The script with a stand-in curl that writes junk where -o points: no network. It notes in tmp_path/seen
    where it wrote and that folder's mode and owner."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    curl = bin_dir / "curl"
    seen = tmp_path / "seen"
    curl.write_text('#!/bin/sh\nwhile [ "$#" -gt 0 ]; do [ "$1" = "-o" ] && { echo junk > "$2"; '
                    f'echo "$2" > {seen}; stat -f "%Lp %u" "$(dirname "$2")" >> {seen} 2>/dev/null || stat -c "%a %u" "$(dirname "$2")" >> {seen}; '
                    'shift; }; shift; done\n')
    curl.chmod(0o755)
    work = tmp_path / "tmp"
    work.mkdir(exist_ok=True)
    env = {**os.environ, "TEST_MEDIA_DIR": str(media), "PATH": f"{bin_dir}:{os.environ['PATH']}", "TMPDIR": str(work)}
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


def test_the_download_goes_to_a_private_folder_outside_the_media_folder(tmp_path):
    """Aikido 1241658516: no temporary file inside the media folder, where another user could race it."""
    media = tmp_path / "media"
    run(media, tmp_path)
    written, mode_owner = (tmp_path / "seen").read_text().split("\n")[:2]
    written = Path(written).resolve()
    assert media.resolve() not in written.parents
    mode, owner = mode_owner.split()
    assert mode == "700" and int(owner) == os.getuid()
    assert list((tmp_path / "tmp").iterdir()) == []  # the private folder is gone afterwards


@pytest.mark.parametrize("mode", [0o770, 0o707, 0o777])
def test_a_media_folder_others_can_write_to_is_refused(tmp_path, mode):
    media = tmp_path / "media"
    media.mkdir()
    media.chmod(mode)
    result = run(media, tmp_path)
    assert result.returncode != 0 and "written by other users" in result.stderr
    assert not (tmp_path / "seen").exists()  # nothing was downloaded


def test_a_file_with_another_checksum_is_not_replaced(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    (media / NAME).write_text("mine\n")
    result = run(media, tmp_path)
    assert result.returncode != 0 and "another checksum" in result.stderr
    assert (media / NAME).read_text() == "mine\n"
