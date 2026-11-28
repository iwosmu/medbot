"""Run several vision-language models on the same pictures and compare their assessments.

    uv run python scripts/compare-models.py                      # the two default local models
    uv run python scripts/compare-models.py mlx:REPO mlx:REPO2   # others, as provider:model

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
from assess.report import find, load_evidence, read
from assess.schema import FINDING_NAMES
from assess.transcript import from_data

HERE = Path(__file__).resolve().parents[1]
DEFAULT = ["mlx:lmstudio-community/gemma-4-12B-it-MLX-4bit", "mlx:lmstudio-community/Qwen3.5-9B-MLX-4bit"]


def main() -> int:
    names = sys.argv[1:] or DEFAULT
    cases = json.loads((HERE / "compare" / "cases.json").read_text())["cases"]
    only = [n for n in names if n.startswith("case=")]
    names = [n for n in names if not n.startswith("case=")] or DEFAULT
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
        provider = providers.get(provider_name, model or None)
        load_s = round(time.perf_counter() - started, 1)
        rows = []
        for case in cases:
            evidence = load_evidence(case["dir"], read(case["dir"]))
            transcript = from_data(case["transcript"]) if case["transcript"] else None
            result = assess(evidence, transcript, provider)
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
        for row in data["rows"]:
            cells = [f"{c['value']}{'' if c['ok'] else ' ✗'}{' (' + c['confidence'] + ')' if c['confidence'] else ''}" for c in row["cells"].values()]
            lines.append(f"| {name.split('/')[-1]} | {row['case']} | " + " | ".join(cells) + f" | {row['right']}/{len(FINDING_NAMES)} | {row['wrong_sure']} | {row['elapsed_s']} |")
        total = sum(r["right"] for r in data["rows"])
        sure = sum(r["wrong_sure"] for r in data["rows"])
        seconds = [r["elapsed_s"] for r in data["rows"]]
        lines.append(f"| **{name.split('/')[-1]}** | **all** |" + " |" * len(FINDING_NAMES) + f" **{total}/{len(FINDING_NAMES) * len(data['rows'])}** | **{sure}** | **{round(sum(seconds) / len(seconds), 1)} mean** |")
    table = "\n".join(lines)
    (out / "table.md").write_text(table + "\n")
    print("\n" + table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
