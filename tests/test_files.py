"""Local files are read through one checked path (medbot.files): kind, size, place."""

from __future__ import annotations

import os

import pytest

from medbot import files
from medbot.app import load_map
from medbot.localize.tagmap import TagMap


def test_reads_a_file_of_the_right_kind(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text("x: 1\n")
    assert files.read_text(p, (".yaml",), 100) == "x: 1\n"


def test_refuses_another_suffix_a_directory_a_large_file_and_a_missing_one(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    with pytest.raises(ValueError, match="expected"):
        files.read_text(tmp_path / "a.txt", (".yaml",), 100)
    (tmp_path / "d.yaml").mkdir()
    with pytest.raises(ValueError, match="regular file"):
        files.read_text(tmp_path / "d.yaml", (".yaml",), 100)
    (tmp_path / "big.yaml").write_text("x" * 101)
    with pytest.raises(ValueError, match="more than"):
        files.read_text(tmp_path / "big.yaml", (".yaml",), 100)
    with pytest.raises(FileNotFoundError):
        files.read_text(tmp_path / "none.yaml", (".yaml",), 100)


def test_a_link_is_judged_by_what_it_points_to(tmp_path):
    (tmp_path / "secret.key").write_text("k")
    os.symlink(tmp_path / "secret.key", tmp_path / "map.yaml")
    with pytest.raises(ValueError, match="expected"):
        files.read_text(tmp_path / "map.yaml", (".yaml",), 100)


def test_inside_keeps_a_name_from_a_file_in_its_folder(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "x.png").write_bytes(b"p")
    with pytest.raises(ValueError, match="inside"):
        files.checked(tmp_path / "out" / ".." / "x.png", (".png",), 100, inside=tmp_path / "out")


def test_a_map_that_names_a_file_of_another_kind_is_refused(tmp_path):
    (tmp_path / "id_rsa").write_text("not a picture")
    (tmp_path / "m.yaml").write_text("image: id_rsa\nresolution: 0.05\norigin: [0, 0, 0]\n")
    with pytest.raises(ValueError, match="not a PNG"):
        load_map(tmp_path / "m.yaml")


def test_a_tag_map_must_be_yaml(tmp_path):
    (tmp_path / "tags.conf").write_text("tags: []\n")
    with pytest.raises(ValueError, match="expected"):
        TagMap.load(tmp_path / "tags.conf")
