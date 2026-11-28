import gzip
import importlib.util
import json
import lzma
import subprocess
import zipfile
from pathlib import Path

import pytest
import room

spec = importlib.util.spec_from_file_location(
    "prepare_fleet_scan",
    Path(__file__).resolve().parents[1] / "scripts/prepare_fleet_scan.py",
)
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


def test_build_xz_cloud_and_reuse_without_original(tmp_path, monkeypatch):
    scan = tmp_path / "room.ply"
    room.write_ply(scan, room.as_phone_scan(room.make_room(density=1200)))
    compressed = scan.with_suffix(".ply.xz")
    compressed.write_bytes(lzma.compress(scan.read_bytes()))
    out = tmp_path / "reference"
    path = prepare.prepare_scan(compressed, output_dir=out)
    cloud = prepare.load_cloud(path)
    assert path == out / "space.yaml"
    assert prepare.load_map(path)["cells"]
    assert cloud["source"] == scan.name and cloud["count"] > 1000
    assert json.loads((out / "capture.json").read_text())["sha256"] == prepare.sha256(
        scan
    )

    monkeypatch.setattr(
        prepare.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("Converted again"),
    )
    assert prepare.prepare_scan(scan, output_dir=out) == path
    scan.unlink()
    compressed.unlink()
    assert prepare.prepare_scan(output_dir=out) == path
    scan.write_bytes(b"other data with the same name")
    with pytest.raises(ValueError, match="already contains another capture"):
        prepare.prepare_scan(scan, output_dir=out)
    assert prepare.load_cloud(path)["count"] == cloud["count"]


@pytest.mark.parametrize("extension", ["zip", "gz"])
def test_unpack_file_name_and_contents(tmp_path, extension):
    work = tmp_path / "work"
    work.mkdir()
    if extension == "gz":
        source = tmp_path / "a.ply.gz"
        source.write_bytes(gzip.compress(b"ply"))
    else:
        source = tmp_path / "scan.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("__MACOSX/nested/._a.ply", b"mac metadata")
            archive.writestr("../nested/a.ply", b"ply")
    assert prepare.unpack(source, work) == work / "a.ply"
    assert (work / "a.ply").read_bytes() == b"ply"


def test_failed_conversion_preserves_original_and_publishes_nothing(tmp_path):
    source = tmp_path / "bad.ply"
    source.write_bytes(b"bad")
    out = tmp_path / "reference"
    with pytest.raises(subprocess.CalledProcessError):
        prepare.prepare_scan(source, output_dir=out)
    assert not out.exists()
    assert source.read_bytes() == b"bad"
    assert list(tmp_path.glob(".fleet-scan-*")) == []


def test_optional_model_can_be_added_to_cached_points(tmp_path):
    pytest.importorskip("cv2")
    scan = tmp_path / "test-room.ply"
    room.write_ply(scan, room.as_phone_scan(room.make_room()))
    out = tmp_path / "reference"
    path = prepare.prepare_scan(scan, output_dir=out)
    points_version = prepare.file_version(out / "space.points.bin")
    assert prepare.load_model(path) is None
    assert prepare.prepare_scan(scan, model=True, output_dir=out) == path
    assert prepare.load_model(path)["walls"]
    assert prepare.file_version(out / "space.points.bin") == points_version
    scan.unlink()
    assert prepare.prepare_scan(model=True, output_dir=out) == path


def test_automatic_discovery_waits_for_completed_exact_file(tmp_path, monkeypatch):
    monkeypatch.setattr(prepare, "ROOT", tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    pending = downloads / (prepare.ASSET + ".download")
    pending.write_bytes(lzma.compress(b"other capture"))
    assert prepare.find_release_capture() is None
    asset = downloads / prepare.ASSET
    pending.rename(asset)
    assert prepare.find_release_capture() == asset
    with pytest.raises(ValueError, match="does not match"):
        prepare.prepare_scan(output_dir=tmp_path / "reference")
