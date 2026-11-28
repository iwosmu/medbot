"""Run several vision-language models on the same pictures and compare their assessments.

    uv run python scripts/compare-models.py                      # the two default local models, and Gemini
    uv run python scripts/compare-models.py mlx:REPO mlx:REPO2   # others, as provider:model
    uv run python scripts/compare-models.py gemini case=street   # one provider, one case

Gemini is the third column. It runs only when a credential is set
(GEMINI_API_KEY, or the Vertex AI variables): it sends the test pictures to
Google and needs internet. A model that cannot run or cannot answer gets a
row that says why. It gets no score and stops nothing.

For each case in compare/cases.json it runs find once (the pictures are then
the same for every model), then each model's assessment. It writes each
assessment, and a table, under reports/compare/.

The score counts findings that match the accepted answers in cases.json.
Those answers are our own reading of staged and everyday scenes, not a
medical ground truth, and six cases are far too few to rank models in
general. "wrong and sure" counts wrong findings given with high confidence:
the kind that would mislead an operator most.
"""

from __future__ import annotations

import gc
import json
import sys
import time
from pathlib import Path

from assess import providers
from assess.assess import assess
from assess.find import PersonDetector
from assess.providers import gemini
from assess.providers.base import ProviderError
from assess.report import find, load_evidence, read
from assess.schema import FINDING_NAMES
from assess.transcript import from_data

HERE = Path(__file__).resolve().parents[1]
LOCAL = ["mlx:lmstudio-community/Qwen3.5-9B-MLX-4bit", "mlx:lmstudio-community/gemma-4-12B-it-MLX-4bit"]


def default_names(env=None) -> list[str]:
    """The models compared when none is named: the local two, and Gemini when a credential for it is set."""
    return LOCAL + ([f"gemini:{gemini.DEFAULT_MODEL}"] if gemini.credential_mode(env) else [])


def main() -> int:
    names = sys.argv[1:]
    cases = json.loads((HERE / "compare" / "cases.json").read_text())["cases"]
    only = [n for n in names if n.startswith("case=")]
    names = [n for n in names if not n.startswith("case=")] or default_names()
    if not gemini.credential_mode() and not any(n.startswith("gemini") for n in names):
        print(f"Gemini is left out: no credential. To add it, {gemini.HOW_TO}.", flush=True)
    if only:
        cases = [c for c in cases if f"case={c['name']}" in only]
    out = HERE / "reports" / "compare"
    out.mkdir(parents=True, exist_ok=True)

    # The pictures: one find per distinct clip segment, shared by every model.
    detector = None
    for case in cases:
        case["dir"] = out / "find" / f"{Path(case['source']).stem}-{case['start']}-{case['max_seconds']}"
        if not (case["dir"] / "report.json").exists():
            detector = detector or PersonDetector()
            find(str(HERE / case["source"]), case["dir"], detector, start_s=case["start"], max_seconds=case["max_seconds"], keep="evidence")
    del detector

    results: dict[str, dict] = {}
    for name in names:
        provider_name, _, model = name.partition(":")
        started = time.perf_counter()
        try:
            provider = providers.get(provider_name, model or None)
        except ProviderError as e:  # no credential, no weights: say it and go on with the other models
            results[name] = {"load_s": None, "error": str(e), "rows": []}
            print(f"{name}  not run: {e}", flush=True)
            continue
        name = f"{provider_name}:{provider.model}"  # with the provider's default model filled in
        load_s = round(time.perf_counter() - started, 1)
        rows = []
        for case in cases:
            evidence = load_evidence(case["dir"], read(case["dir"]))
            transcript = from_data(case["transcript"]) if case["transcript"] else None
            started = time.perf_counter()
            try:
                result = assess(evidence, transcript, provider)
            except ProviderError as e:  # quota, a block, a timeout: a row that says so, with no findings and no score
                rows.append({"case": case["name"], "elapsed_s": round(time.perf_counter() - started, 2), "not_assessed": str(e)})
                print(f"{name}  {case['name']:14s} not assessed: {e}", flush=True)
                continue
            if result.error:  # an answer that could not be used: it is not six honest "cannot tell", so it gets no score
                rows.append({"case": case["name"], "elapsed_s": result.elapsed_s, "not_assessed": result.error})
                print(f"{name}  {case['name']:14s} not assessed: {result.error}", flush=True)
                continue
            slug = name.replace("/", "_").replace(":", "_")
            (out / f"{case['name']}.{slug}.json").write_text(result.model_dump_json(indent=2))
            right = wrong_sure = cannot = 0
            cells = {}
            for field in FINDING_NAMES:
                finding = getattr(result, field)
                ok = finding.value in case["expected"][field]
                right += ok
                wrong_sure += (not ok) and finding.confidence == "high"
                cannot += finding.value == "cannot_tell"
                cells[field] = {"value": finding.value, "confidence": finding.confidence, "ok": ok}
            rows.append({"case": case["name"], "elapsed_s": result.elapsed_s, "right": right, "wrong_sure": wrong_sure, "cannot_tell": cannot, "error": result.error, "notes": result.notes, "cells": cells, "stats": getattr(provider, "last_stats", {})})
            print(f"{name}  {case['name']:14s} {right}/{len(FINDING_NAMES)} right, {wrong_sure} wrong and sure, {result.elapsed_s} s", flush=True)
        results[name] = {"load_s": load_s, "rows": rows}
        del provider
        gc.collect()

    (out / "results.json").write_text(json.dumps(results, indent=2))
    lines = ["| model | case | " + " | ".join(FINDING_NAMES) + " | right | wrong and sure | s |", "|---|---|" + "---|" * (len(FINDING_NAMES) + 3)]
    for name, data in results.items():
        if data.get("error"):
            lines.append(f"| **{name.split('/')[-1]}** | **not run** | {data['error']} |" + " |" * (len(FINDING_NAMES) + 2))
            continue
        scored = [r for r in data["rows"] if "not_assessed" not in r]
        for row in data["rows"]:
            if "not_assessed" in row:
                lines.append(f"| {name.split('/')[-1]} | {row['case']} | not assessed: {row['not_assessed']} |" + " |" * (len(FINDING_NAMES) + 1) + f" {row['elapsed_s']} |")
                continue
            cells = [f"{c['value']}{'' if c['ok'] else ' ✗'}{' (' + c['confidence'] + ')' if c['confidence'] else ''}" for c in row["cells"].values()]
            lines.append(f"| {name.split('/')[-1]} | {row['case']} | " + " | ".join(cells) + f" | {row['right']}/{len(FINDING_NAMES)} | {row['wrong_sure']} | {row['elapsed_s']} |")
        if not scored:
            continue
        total = sum(r["right"] for r in scored)
        sure = sum(r["wrong_sure"] for r in scored)
        seconds = [r["elapsed_s"] for r in scored]
        lines.append(f"| **{name.split('/')[-1]}** | **all assessed ({len(scored)} of {len(data['rows'])})** |" + " |" * len(FINDING_NAMES) + f" **{total}/{len(FINDING_NAMES) * len(scored)}** | **{sure}** | **{round(sum(seconds) / len(seconds), 1)} mean** |")
    table = "\n".join(lines)
    (out / "table.md").write_text(table + "\n")
    print("\n" + table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
