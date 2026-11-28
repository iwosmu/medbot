"""Run find (and assess) on a video and write the report: one JSON file plus the source images.

    <out>/report.json
    <out>/images/f000123.jpg     the frame as the camera sent it, nothing drawn on it
    <out>/boxes/f000123.jpg      a copy of each evidence frame with the boxes drawn, for people

The source image is what every claim must be checked against, so it is kept
clean. The model is shown the saved image, not the frame in memory: the
operator and the model look at the same pixels.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from PIL import Image, ImageDraw

from .assess import Evidence, assess
from .evidence import Detected, main_person, select, sharpness
from .files import MB, checked, read_text
from .find import Box, PersonDetector
from .frames import ReadStats, is_live, read_frames
from .providers.base import Provider, ProviderError
from .schema import DISCLAIMER, SCHEMA_VERSION, Assessment, BoxModel, ImageRef, Transcript

DETECTOR_LICENCE = "Apache-2.0"
JPEG_QUALITY = 92
KEEP = ("detections", "all", "evidence")
# What a report may name as a picture, and how large; report.json itself.
PICTURES = (".jpg", ".jpeg", ".png")
PICTURE_MAX_BYTES = 64 * MB
REPORT_MAX_BYTES = 16 * MB


def public_source(source: str) -> str:
    """The source as it may be written down: a URL loses its user name and password."""
    if "://" not in source:
        return source
    parts = urlsplit(source)
    if parts.username is None and parts.password is None:
        return source
    host = parts.hostname or ""
    if parts.port:
        host += f":{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def _draw(image: Image.Image, boxes, main) -> Image.Image:
    out = image.copy()
    draw = ImageDraw.Draw(out)
    width = max(2, round(max(image.size) / 400))
    for box in boxes:
        colour = (255, 40, 40) if box is main else (255, 200, 0)
        draw.rectangle([box.x1, box.y1, box.x2, box.y2], outline=colour, width=width)
        draw.text((box.x1 + 2 * width, box.y1 + 2 * width), f"{box.confidence:.2f}", fill=colour)
    return out


def find(
    source: str,
    out: Path,
    detector: PersonDetector,
    *,
    every_s: float = 0.5,
    start_s: float = 0.0,
    max_seconds: float | None = None,
    max_frames: int | None = None,
    keep: str = "detections",
    evidence_count: int = 4,
    progress=None,
) -> dict:
    """Detect people in the video, save the source images, choose the evidence. Returns the report so far."""
    if keep not in KEEP:
        raise ValueError(f"keep must be one of {KEEP}")
    if is_live(source) and max_seconds is None and max_frames is None:
        raise ValueError("a live stream has no end: give max_seconds or max_frames")
    images_dir = out / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    detector.warm_up()

    stats = ReadStats()
    frames: list[Detected] = []
    detect_ms: list[float] = []
    started = time.perf_counter()
    for frame in read_frames(source, every_s=every_s, start_s=start_s, max_seconds=max_seconds, max_frames=max_frames, stats=stats):
        boxes = detector.detect(frame.image)
        detect_ms.append(detector.last_ms)
        file = None
        if keep == "all" or boxes:
            file = f"images/f{frame.index:06d}.jpg"
            frame.image.save(out / file, format="JPEG", quality=JPEG_QUALITY)
        sharp = sharpness(frame.image) if boxes else None
        frames.append(Detected(index=frame.index, time_s=frame.time_s, boxes=boxes, file=file, sharpness=sharp))
        if progress:
            progress(frame, boxes)
    wall = time.perf_counter() - started

    chosen = select(frames, stats.width, stats.height, evidence_count)
    if keep == "evidence":
        kept = {f.file for f in chosen}
        for f in frames:
            if f.file and f.file not in kept:
                (out / f.file).unlink(missing_ok=True)
                f.file = None

    evidence_refs = []
    if chosen:
        (out / "boxes").mkdir(exist_ok=True)
    for n, f in enumerate(chosen, start=1):
        with Image.open(out / f.file) as im:
            image = im.convert("RGB")
        person = main_person(f.boxes, image.width, image.height)
        _draw(image, f.boxes, person).save(out / "boxes" / Path(f.file).name, format="JPEG", quality=85)
        evidence_refs.append(
            ImageRef(
                id=f"img{n}",
                file=f.file,
                frame_index=f.index,
                time_s=f.time_s,
                width=image.width,
                height=image.height,
                person=BoxModel(**person.to_dict()) if person else None,
            ).model_dump()
        )

    with_person = sum(1 for f in frames if f.boxes)
    report = {
        "schema_version": SCHEMA_VERSION,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": public_source(source),
        "disclaimer": DISCLAIMER,
        "find": {
            "detector": {
                "model": detector.model_id,
                "revision": detector.revision,
                "licence": DETECTOR_LICENCE,
                "device": detector.device,
                "threshold": detector.threshold,
            },
            "every_s": every_s,
            "start_s": start_s,
            "video": {"codec": stats.codec, "width": stats.width, "height": stats.height},
            "frames_decoded": stats.decoded,
            "frames_sampled": stats.sampled,
            "frames_with_person": with_person,
            "ended": stats.ended,
            "speed": {
                "decode_ms_per_sampled_frame": round(stats.decode_s * 1000 / stats.sampled, 1) if stats.sampled else None,
                "detect_ms_median": round(statistics.median(detect_ms), 1) if detect_ms else None,
                "detect_ms_p95": round(sorted(detect_ms)[max(0, int(len(detect_ms) * 0.95) - 1)], 1) if detect_ms else None,
                "wall_s": round(wall, 2),
            },
        },
        "frames": [
            {"index": f.index, "time_s": f.time_s, "image": f.file, "sharpness": f.sharpness, "boxes": [b.to_dict() for b in f.boxes]}
            for f in frames
        ],
        "evidence": evidence_refs,
        "transcript": None,
        "assessment": None,
        "assessment_note": "not assessed: find only",
    }
    write(out, report)
    return report


def load_evidence(out: Path, report: dict) -> list[Evidence]:
    """The evidence pictures of a written report, read back from its source images."""
    evidence = []
    for ref in report.get("evidence", []):
        # The name comes from report.json: a report from elsewhere must not point outside its own folder,
        # because these pictures go to the model (with gemini, to Google).
        with Image.open(checked(out / ref["file"], PICTURES, PICTURE_MAX_BYTES, inside=out)) as im:
            image = im.convert("RGB")
        box = ref.get("person")
        evidence.append(
            Evidence(
                id=ref["id"],
                image=image,
                frame_index=ref["frame_index"],
                time_s=ref["time_s"],
                person=Box(**box) if box else None,
                file=ref["file"],
            )
        )
    return evidence


def add_assessment(out: Path, report: dict, provider: Provider | None, transcript: Transcript | None) -> Assessment | None:
    """Assess the report's evidence and write the result into the report.

    With no provider, no person or a model that cannot run, no assessment is
    written and `assessment_note` says why. Nothing is made up. An earlier
    assessment in the report is kept. It is also kept when the new answer
    could not be used at all (it did not fit the schema).
    """
    result: Assessment | None = None
    if not report.get("evidence"):
        why = "no person was found"
    elif provider is None:
        why = "no model provider was given"
    else:
        try:
            result = assess(load_evidence(out, report), transcript, provider)
        except ProviderError as e:
            why = str(e)
    earlier = report.get("assessment")
    if result is not None and result.error and earlier is not None and not earlier.get("error"):
        # The new answer is unusable. It must not replace findings that were usable.
        why = f"{result.model.provider}:{result.model.name}: {result.error}"
        result = None
    if result is not None:
        report["transcript"] = transcript.model_dump() if transcript is not None and not transcript.empty else None
        report["assessment"] = result.model_dump()
        report["assessment_note"] = None
    elif report.get("assessment") is not None:
        # An earlier assessment is in the report. A failed new one must not wipe it.
        report["assessment_note"] = f"the earlier assessment was kept; a new one was not made: {why}"
    else:
        report["transcript"] = transcript.model_dump() if transcript is not None and not transcript.empty else None
        report["assessment_note"] = f"not assessed: {why}"
    write(out, report)
    return result


def write(out: Path, report: dict) -> Path:
    path = out / "report.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def read(out: Path) -> dict:
    return json.loads(read_text(out / "report.json", (".json",), REPORT_MAX_BYTES))
