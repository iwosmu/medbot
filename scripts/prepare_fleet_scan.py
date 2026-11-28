"""Prepare the fleet panel's measured point cloud and map.

Run without arguments to reuse maps/reference/space.yaml or to prepare the
project's November 28 capture from scans/ or Downloads. A positional PLY,
.ply.xz, .ply.gz or single-PLY .zip selects another capture. Use --output-dir
to keep different captures side by side. --model also exports the floor and
wall model when the project's OpenCV dependency is installed.
"""

from __future__ import annotations

import argparse
import fcntl
import gzip
import hashlib
import json
import lzma
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.request import urlopen

from medbot.app import load_map
from medbot.panel import load_cloud
from medbot.panel.model import load_model

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "maps" / "reference"
RELEASE = "scan-2026-11-28"
CAPTURE = "Untitled_Scan_13_19_42.ply"
# The uncompressed PLY in the project's 2026-11-28 release.
RELEASE_SHA256 = "d1b687fc7a151ebf2288838f4273a786d607dc3aef58d7aea806d096dbb7e86a"
ASSET = CAPTURE + ".xz"
RELEASE_PAGE = f"https://github.com/iwosmu/medbot/releases/tag/{RELEASE}"
DOWNLOAD_URL = f"https://github.com/iwosmu/medbot/releases/download/{RELEASE}/{ASSET}"


def fetch_release(folder: Path) -> Path:
    target = folder / ASSET
    print(f"Downloading {ASSET} from release {RELEASE}…", file=sys.stderr, flush=True)
    try:
        with urlopen(DOWNLOAD_URL, timeout=60) as response, target.open("xb") as stream:
            shutil.copyfileobj(response, stream, length=1024 * 1024)
    except OSError as exc:
        raise ValueError(
            f"Download {ASSET} from {RELEASE_PAGE} to Downloads, then run again. ({exc})"
        ) from exc
    return target


def find_release_capture() -> Path | None:
    for folder in (ROOT / "scans", Path.home() / "Downloads"):
        for name in (CAPTURE, ASSET, CAPTURE + ".gz"):
            candidate = folder / name
            if candidate.is_file():
                return candidate
    return None


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unpack(source: Path, folder: Path) -> Path:
    """Keep the original PLY name for the panel's source label. Copy only the selected member."""
    name = source.name.lower()
    if name.endswith(".ply"):
        return source
    if name.endswith((".ply.gz", ".ply.xz")):
        target = folder / source.stem
        decompress = lzma.open if name.endswith(".xz") else gzip.open
        with decompress(source, "rb") as data, target.open("xb") as out:
            shutil.copyfileobj(data, out, length=1024 * 1024)
        return target
    if name.endswith(".zip"):
        with zipfile.ZipFile(source) as archive:
            members = [
                m
                for m in archive.infolist()
                if m.filename.lower().endswith(".ply")
                and not Path(m.filename).name.startswith("._")
                and "__MACOSX" not in Path(m.filename).parts
            ]
            if len(members) != 1:
                raise ValueError(
                    f"{source.name} must contain one PLY. Select the desired PLY directly."
                )
            target = folder / Path(members[0].filename).name
            with archive.open(members[0]) as data, target.open("xb") as out:
                shutil.copyfileobj(data, out, length=1024 * 1024)
        return target
    raise ValueError(
        f"{source.name}: select a .ply, .ply.xz, .ply.gz or .zip containing one PLY."
    )


def checked_map(folder: Path) -> Path:
    path = folder / "space.yaml"
    load_map(path)
    cloud = load_cloud(path)
    if not cloud or not cloud["count"]:
        raise ValueError(f"{path} has no measured points.")
    return path


def file_version(path: Path) -> tuple[int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def prepare_scan(
    source: Path | None = None,
    *,
    output_dir: Path = DEFAULT_OUTPUT,
    release: bool = False,
    model: bool = False,
) -> Path:
    if source is not None and release:
        raise ValueError("Choose a local capture or the GitHub release.")
    output_dir = Path(output_dir).expanduser().absolute()
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    # The first conversion can take gigabytes of RAM. A second launcher waits for its result.
    with (output_dir.parent / f".{output_dir.name}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cached = None
        provenance = {}
        if output_dir.exists() and (
            not output_dir.is_dir() or any(output_dir.iterdir())
        ):
            cached = checked_map(output_dir)
            model_ready = not model or load_model(cached) is not None
            manifest = output_dir / "capture.json"
            if manifest.is_file():
                provenance = json.loads(manifest.read_text())
            if release and provenance.get("sha256") != RELEASE_SHA256:
                raise ValueError(
                    f"{output_dir} already contains another capture. Use another output directory."
                )
            if source is None and model_ready:
                return cached
            if not provenance.get("sha256"):
                raise ValueError(
                    f"{output_dir} already contains a map of unknown origin. Use another output directory."
                )
            if source is None and provenance["sha256"] != RELEASE_SHA256:
                raise ValueError(
                    f"Select the original PLY for {cached.name} to add its floor and wall model."
                )
        discovering = source is None
        if discovering:
            source = find_release_capture()
            if source is None and not release:
                raise ValueError(
                    f"Select a local PLY, or download {ASSET} to Downloads from {RELEASE_PAGE}."
                )
        with tempfile.TemporaryDirectory(
            prefix=".fleet-scan-", dir=output_dir.parent
        ) as temp:
            work = Path(temp)
            capture = (
                Path(source).expanduser().resolve(strict=True)
                if source
                else fetch_release(work)
            )
            if capture.suffix.lower() != ".ply":
                print(f"Unpacking {capture.name}…", file=sys.stderr, flush=True)
            scan = unpack(capture, work)
            before = file_version(scan)
            digest = sha256(scan)
            if discovering and digest != RELEASE_SHA256:
                raise ValueError(
                    f"{capture.name} does not match the project's {RELEASE} capture. Select a local PLY explicitly."
                )
            if cached:
                if provenance.get("sha256") != digest:
                    raise ValueError(
                        f"{output_dir} already contains another capture. Use another output directory."
                    )
                if model_ready:
                    return cached
            bundle = work / "map"
            bundle.mkdir()
            out = bundle / "space"
            if not cached:
                print(
                    f"Building the floor map and point cloud from {scan.name}…",
                    file=sys.stderr,
                    flush=True,
                )
                subprocess.run(
                    [
                        sys.executable,
                        ROOT / "scripts/scan-to-map.py",
                        scan,
                        "--cloud",
                        "-o",
                        out,
                    ],
                    stdout=sys.stderr,
                    check=True,
                )
                checked_map(bundle)
            if model:
                print(
                    f"Building the optional floor and wall model from {scan.name}…",
                    file=sys.stderr,
                    flush=True,
                )
                subprocess.run(
                    [
                        sys.executable,
                        ROOT / "scripts/scan-to-model.py",
                        scan,
                        "--map",
                        cached or out.with_suffix(".yaml"),
                        "--out",
                        out,
                    ],
                    stdout=sys.stderr,
                    check=True,
                )
                load_model(out.with_suffix(".yaml"))
            if file_version(scan) != before:
                raise ValueError(
                    f"{scan.name} changed while its map was being prepared. Retry with the completed file."
                )
            if cached:
                os.rename(bundle / "space.model.json", output_dir / "space.model.json")
            else:
                provenance = {
                    "source": scan.name,
                    "sha256": digest,
                    "release": RELEASE if digest == RELEASE_SHA256 else None,
                }
                (bundle / "capture.json").write_text(json.dumps(provenance) + "\n")
                os.rename(bundle, output_dir)
        return output_dir / "space.yaml"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument(
        "capture",
        nargs="?",
        type=Path,
        help="local .ply, .ply.xz, .ply.gz or single-PLY .zip",
    )
    inputs.add_argument(
        "--release",
        action="store_true",
        help=f"use the project's {RELEASE} capture, downloading it if needed",
    )
    parser.add_argument(
        "--model",
        action="store_true",
        help="also export the optional floor and wall model (requires OpenCV)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="directory for this capture (default: maps/reference)",
    )
    args = parser.parse_args()
    try:
        print(
            prepare_scan(
                args.capture,
                release=args.release,
                output_dir=args.output_dir,
                model=args.model,
            )
        )
    except (
        OSError,
        ValueError,
        EOFError,
        lzma.LZMAError,
        zipfile.BadZipFile,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"Could not prepare the fleet scan: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
