"""The command line: find people in a video, assess the person found, write the report.

    assess find SOURCE            people only: boxes, source images, speed
    assess run SOURCE --provider mlx [--transcript FILE]
                                  find, then a first assessment by a model
    assess reassess REPORT_DIR --provider mlx [--model NAME] [--transcript FILE]
                                  assess a report that find already wrote
    assess models --provider gemini
                                  the models the account can use, from the live API

--provider is mlx (on this Mac, no network), gemini (Google, needs internet
and a credential) or anthropic. With gemini, pictures of the person go to Google.

SOURCE is a video file or a stream address (rtsp://...). A stream needs
--max-seconds or --max-frames. Reports go to ./reports/, which git ignores.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from . import providers
from .find import DEFAULT_MODEL, DEFAULT_THRESHOLD, PersonDetector
from .frames import is_live
from .providers.base import ProviderError
from .report import KEEP, add_assessment, find, public_source, read
from .report import write as write_report
from .schema import FINDING_NAMES
from .terminal import safe
from .transcript import load as load_transcript

EXIT_USAGE = 2
EXIT_NO_PERSON = 3
EXIT_NOT_ASSESSED = 4


def say(*parts, file=None) -> None:
    """print, with control characters made visible: the text can come from a model or a provider."""
    print(safe(" ".join(str(p) for p in parts)), file=file if file is not None else sys.stdout, flush=True)


def default_out(source: str) -> Path:
    name = re.sub(r"[^A-Za-z0-9]+", "-", Path(public_source(source).split("://")[-1]).stem or "stream").strip("-")[:40]
    return Path("reports") / f"{datetime.now():%Y%m%d-%H%M%S}-{name or 'video'}"


def _find_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("source", help="a video file, or a stream address such as rtsp://127.0.0.1:8554/phone")
    p.add_argument("--out", type=Path, help="the report's directory (default: reports/<time>-<name>)")
    p.add_argument("--every", type=float, default=0.5, metavar="S", help="look at one frame every S seconds (default 0.5)")
    p.add_argument("--start", type=float, default=0.0, metavar="S", help="begin S seconds into a file (a stream ignores it)")
    p.add_argument("--max-seconds", type=float, help="stop after this much video; a stream needs this or --max-frames")
    p.add_argument("--max-frames", type=int, help="stop after this many sampled frames")
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD, help=f"lowest detector confidence kept (default {DEFAULT_THRESHOLD})")
    p.add_argument("--detector", default=DEFAULT_MODEL, help=f"the detector's model (default {DEFAULT_MODEL})")
    p.add_argument("--device", help="mps, cuda or cpu (default: the best there is)")
    p.add_argument("--keep", choices=KEEP, default="detections", help="which source images to keep (default: frames with a person)")
    p.add_argument("--evidence", type=int, default=4, metavar="N", help="how many pictures the assessment rests on (default 4)")


def _assess_args(p: argparse.ArgumentParser, required: bool) -> None:
    p.add_argument("--provider", choices=providers.NAMES, required=required, help="the vision-language model's provider")
    p.add_argument("--model", help="the model's name at that provider (default: the provider's own)")
    p.add_argument("--transcript", type=Path, help="the interview: a .txt file, or .json with 'text' and/or 'qa' pairs")
    p.add_argument("--timeout", type=float, metavar="S", help="gemini only: give up on an answer after S seconds (default 60)")


def _run_find(args) -> tuple[Path, dict]:
    if is_live(args.source) and args.max_seconds is None and args.max_frames is None:
        say("a stream has no end: give --max-seconds or --max-frames", file=sys.stderr)
        raise SystemExit(EXIT_USAGE)
    out = args.out or default_out(args.source)
    detector = PersonDetector(args.detector, device=args.device, threshold=args.threshold)

    def progress(frame, boxes):
        best = f"{boxes[0].confidence:.2f}" if boxes else "-"
        print(f"\r  t={frame.time_s:7.1f} s  people={len(boxes)}  best={best}   ", end="", file=sys.stderr, flush=True)

    report = find(
        args.source,
        out,
        detector,
        every_s=args.every,
        start_s=args.start,
        max_seconds=args.max_seconds,
        max_frames=args.max_frames,
        keep=args.keep,
        evidence_count=args.evidence,
        progress=progress,
    )
    print(file=sys.stderr)
    f = report["find"]
    s = f["speed"]
    say(
        f"find: {f['frames_with_person']} of {f['frames_sampled']} sampled frames have a person "
        f"({f['frames_decoded']} decoded, {f['video']['codec']} {f['video']['width']}x{f['video']['height']}). "
        f"Detector {s['detect_ms_median']} ms median, {s['detect_ms_p95']} ms p95 on {f['detector']['device']}; "
        f"decode {s['decode_ms_per_sampled_frame']} ms per sampled frame; {s['wall_s']} s in all."
    )
    return out, report


def _run_assess(args, out: Path, report: dict) -> int:
    if not report.get("evidence"):
        add_assessment(out, report, None, None)
        say(f"no person found, nothing to assess. Report: {out / 'report.json'}")
        return EXIT_NO_PERSON
    transcript = load_transcript(args.transcript) if args.transcript else None
    try:
        if args.timeout is None:
            provider = providers.get(args.provider, args.model)
        else:
            provider = providers.get(args.provider, args.model, timeout=args.timeout)
    except ProviderError as e:  # the model cannot load: say why there is no new assessment
        add_assessment(out, report, None, transcript)
        report["assessment_note"] = report["assessment_note"].replace("no model provider was given", str(e))
        write_report(out, report)
        say(report["assessment_note"], file=sys.stderr)
        return EXIT_NOT_ASSESSED
    result = add_assessment(out, report, provider, transcript)
    if result is None:
        say(report["assessment_note"], file=sys.stderr)
        return EXIT_NOT_ASSESSED
    say(f"assessment by {result.model.provider}:{result.model.name} in {result.elapsed_s} s")
    stats = getattr(provider, "last_stats", None)
    if stats:
        say("  " + ", ".join(f"{key}={value}" for key, value in stats.items() if value is not None))
    if result.error:
        say(f"  ERROR: {result.error}")
    for picture in result.seen:
        say(f"  {picture.image}: {picture.text}")
    for name in FINDING_NAMES:
        finding = getattr(result, name)
        sure = f" ({finding.confidence})" if finding.confidence else ""
        source = ", ".join(finding.images) + (" + transcript" if finding.transcript_quote else "")
        say(f"  {name:22s} {finding.value}{sure}  [{source or 'no source'}]  {finding.reason}")
    for note in result.notes:
        say(f"  note: {note}")
    say(f"  {result.disclaimer}")
    say(f"Report: {out / 'report.json'}")
    return 0


def _run_models(args) -> int:
    """List the models the credential can use. The list comes from the live API, never from this code."""
    from .providers import gemini

    try:
        models = gemini.list_models(timeout_s=args.timeout or gemini.DEFAULT_TIMEOUT_S)
    except ProviderError as e:
        say(str(e), file=sys.stderr)
        return EXIT_NOT_ASSESSED
    ids = set()
    for model in sorted(models, key=lambda m: m["name"]):
        ids.add(model["name"].split("/")[-1])
        actions = ", ".join(model["actions"]) or "actions not said"
        say(f"{model['name']:50s} {model['display_name']:36s} {actions}")
    found = "is in this list" if gemini.DEFAULT_MODEL in ids else "is NOT in this list"
    say(f"{len(models)} models. The default, {gemini.DEFAULT_MODEL}, {found}.")
    if gemini.DEFAULT_MODEL not in ids and gemini.FALLBACK_MODEL in ids:
        say(f"The automatic fallback {gemini.FALLBACK_MODEL} is listed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="assess", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_find = sub.add_parser("find", help="find people: boxes, source images, speed")
    _find_args(p_find)
    p_run = sub.add_parser("run", help="find, then assess the person with a model")
    _find_args(p_run)
    _assess_args(p_run, required=True)
    p_re = sub.add_parser("reassess", help="assess a report that find already wrote")
    p_re.add_argument("report", type=Path, help="the report's directory")
    _assess_args(p_re, required=True)
    p_models = sub.add_parser("models", help="list the models the account can use, from the live API")
    p_models.add_argument("--provider", choices=("gemini",), required=True, help="only gemini has a list to ask for")
    p_models.add_argument("--timeout", type=float, metavar="S", help="give up after S seconds (default 60)")
    args = parser.parse_args(argv)

    if args.command == "models":
        return _run_models(args)
    if args.command != "find" and args.timeout is not None and args.provider != "gemini":
        say(f"--timeout is for --provider gemini; {args.provider} has none", file=sys.stderr)
        return EXIT_USAGE

    if args.command == "find":
        out, report = _run_find(args)
        say(f"Report: {out / 'report.json'}")
        return 0 if report["evidence"] else EXIT_NO_PERSON
    if args.command == "run":
        out, report = _run_find(args)
        return _run_assess(args, out, report)
    out = args.report
    if not (out / "report.json").exists():
        say(f"no report.json in {out}", file=sys.stderr)
        return EXIT_USAGE
    return _run_assess(args, out, read(out))


if __name__ == "__main__":
    raise SystemExit(main())
