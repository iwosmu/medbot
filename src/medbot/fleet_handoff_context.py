"""Citeable, mission-scoped evidence for a new logistics handoff."""

import asyncio
import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from .fleet_events import KINDS, TIMELINE_KINDS, _elapsed_ms
from .fleet_notes import ACCOUNT_LABEL, notes_evidence
from .fleet_sites import SITES


def _utc(timestamp):
    return timestamp.replace(" ", "T") + "Z" if timestamp else None


def _counts(record):
    # The remote schema also accepts strings written outside this gateway.
    return {k: n for k, n in record["counts"].items() if k in KINDS}


def _frame_observation(inputs, result):
    # A model can paraphrase an old venue snippet without citing it. Check what
    # the model actually received before considering any part of its summary.
    refs = inputs.get("evidence") or {}
    cited = result.get("source_ids") or []
    original_labels = (
        "Gateway event ",
        "Operator-stated mission objective",
        ACCOUNT_LABEL,
        "Operator-reported conversation outcome (no transcript)",
    )
    if (
        inputs.get("sources") != []
        or "F1" not in refs
        or "F1" not in cited
        or any(not re.fullmatch(r"O[0-9]+|F1", ref) for ref in (*refs, *cited))
        or any(
            not text.startswith(original_labels)
            for text in inputs.get("observations", [])
        )
        or any(
            not text.startswith(original_labels)
            for key, text in refs.items()
            if key != "F1"
        )
    ):
        return None
    sentences = re.split(r"(?<=[.!?])\s+|\n+", result.get("summary") or "")
    excerpts = []
    for sentence in sentences:
        if (
            set(re.findall(r"\b[A-Z][0-9]+\b", sentence)) == {"F1"}
            and "[F1]" in sentence
        ):
            # Local note citations refer to the old prompt, not the new handoff.
            excerpts.append(sentence.replace("[F1]", "").strip().replace(" .", "."))
    return " ".join(excerpts) or None


def submitted_accounts(db, mission, robot):
    """Include an earlier different submission even if later notes repeat the latest one."""
    rows = db.execute(
        """WITH ranked AS (
               SELECT id,created_at,json_extract(inputs,'$.conversation_outcome') AS account,
                      row_number() OVER (ORDER BY id) AS seq, count(*) OVER () AS total
               FROM mission_notes WHERE mission=? AND robot=?
                 AND json_type(inputs,'$.conversation_outcome')='text'
           ), earlier AS (
               SELECT max(seq) AS previous FROM ranked
               WHERE account != (SELECT account FROM ranked WHERE seq=total)
           )
           SELECT id,created_at,account,seq,total,previous FROM ranked CROSS JOIN earlier
           WHERE seq IN (1,(total+1)/2,total,previous) ORDER BY seq""",
        (mission, robot),
    ).fetchall()
    total = rows[0][4] if rows else 0
    sample = {
        "source": ACCOUNT_LABEL,
        "time_basis": "Notebook submission time. Speaker, encounter and event time require attribution in the account.",
        "total_notes_with_field": total,
        "omitted_notes": total - len(rows),
        "sampling": "First, middle, latest and last earlier submission with wording different from the latest.",
        "notes": [
            {
                "note_id": note_id,
                "recorded_at": at,
                "operator_submitted_account": account[:400],
                "latest_submission": seq == total,
                "last_earlier_distinct_submission": seq == previous,
            }
            for note_id, at, account, seq, total, previous in rows
        ],
    }
    # Four unusually escape-heavy accounts can exceed the handoff record-size
    # limit. Drop the optional middle example rather than cutting attribution.
    if len(rows) == 4 and len(json.dumps(sample, ensure_ascii=False).encode()) > 8192:
        sample["notes"] = [
            entry
            for index, entry in enumerate(sample["notes"])
            if index == 0
            or entry["latest_submission"]
            or entry["last_earlier_distinct_submission"]
        ]
        sample["omitted_notes"] = total - len(sample["notes"])
        sample["sampling"] = (
            "First, latest and last earlier submission with wording different from the latest."
        )
    return sample


def _sample_frames(db, mission, robot):
    rows = db.execute(
        """WITH ranked AS (
            SELECT id, row_number() OVER (ORDER BY id) AS seq, count(*) OVER () AS total
            FROM mission_notes WHERE mission=? AND robot=? AND json_type(inputs,?)='text'
        ) SELECT id,created_at,inputs,result,total FROM ranked JOIN mission_notes USING (id)
          WHERE seq IN (1,(total+1)/2,total) ORDER BY id""",
        (mission, robot, "$.frame_source"),
    ).fetchall()
    items = []
    for note_id, at, packed, generated, _ in rows:
        inputs = json.loads(packed)
        entry = {"note_id": note_id, "recorded_at": at}
        entry["operator_selected_frame_source"] = inputs["frame_source"]
        result = json.loads(generated) if generated else {}
        observation = _frame_observation(inputs, result)
        if observation:
            entry["prior_model_frame_interpretation"] = observation[:320]
            entry["excerpt_truncated"] = len(observation) > 320
        else:
            entry["description_status"] = (
                "No separately attributable frame description."
            )
        items.append(entry)
    total = rows[0][-1] if rows else 0
    return {
        "total_notes_with_field": total,
        "omitted_notes": total - len(items),
        "sampling": "First, middle and latest submitted notes with this field.",
        "notes": items,
    }


def _references(timeline, counts):
    kinds = (
        "incident_created",
        "incident_updated",
        "incident_deleted",
        "simulated_person_reported",
        "camera_clip_saved",
    )
    counts = {k: counts[k] for k in kinds if k in counts}
    events = []
    for row in timeline["events"]:
        kind = row["kind"]
        if kind not in counts:
            continue
        entry = {"captured_at": row["captured_at"], "kind": kind}
        ref = row.get("correlation_id")
        if kind == "camera_clip_saved":
            if ref and re.fullmatch(r"[0-9a-f]{32}", ref):
                entry["clip_id"] = ref
            if row.get("duration_ms") is not None:
                entry["duration_ms"] = row["duration_ms"]
        elif ref and re.fullmatch(r"[a-z0-9]{4}", ref):
            entry["incident_id"] = ref
        events.append(entry)
    return {
        "sampling": "First two and latest two events per reference kind.",
        "counts": counts,
        "omitted_events": sum(counts.values()) - len(events),
        "events": events,
    }


def _notebook_records(path, mission, robot):
    with closing(
        sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)
    ) as db:
        db.execute("BEGIN")
        coverage = notes_evidence(db, mission, robot, coverage_only=True)["N0"]
        coverage["notebook_read_at"] = datetime.now(UTC).isoformat(
            timespec="milliseconds"
        )
        records = {"A6": coverage}
        if coverage["total"]:
            records["A7"] = submitted_accounts(db, mission, robot)
            records["A8"] = _sample_frames(db, mission, robot)
        return records


def _milestones(timeline, started_at):
    rows = timeline["events"]
    # Evenly sample the recorder's already chronological, per-kind bounded
    # timeline. First/last stage times are independently retained in A3.
    if len(rows) > 20:
        rows = [rows[i * (len(rows) - 1) // 19] for i in range(20)]
    events = [{k: row[k] for k in ("kind", "source", "captured_at")} for row in rows]
    for event in events:
        event["mission_elapsed_ms"] = _elapsed_ms(started_at, event["captured_at"])
    return {
        "total_events": timeline["total_events"],
        "omitted_events": timeline["total_events"] - len(rows),
        "sampling": "Up to 20 events across the first two and final two occurrences of each milestone kind.",
        "events": events,
    }


def mission_timing_evidence(fleet, mission, robot, local):
    """Use the recorded mission-start source where available, independently of current wiring."""
    starts = [
        row["source"]
        for row in local["timeline"]["events"]
        if row["kind"] == "mission_started"
    ]
    mode = "unknown"
    basis = "No unambiguous transport label on the recorded mission start."
    active = getattr(fleet, "missions", {}).get(robot) == mission
    if local["counts"].get("mission_started") == 1 and starts in (
        ["simulator"],
        ["station"],
    ):
        mode = "simulated" if starts[0] == "simulator" else "station"
        basis = "Gateway transport recorded at mission start."
    elif robot in SITES and active:
        mode = (
            "simulated" if fleet.site_details(SITES[robot])["simulated"] else "station"
        )
        basis = "Active robot link configuration at collection; the start record has no unambiguous transport."

    first = local["first_seen"]
    start = first.get("mission_started")
    milestones = {}
    for stage in (
        "simulated_search_started",
        "simulated_person_found",
        "simulated_person_reported",
        "incident_created",
        "mission_note_saved",
        "handoff_reviewed",
        "handoff_acknowledged",
    ):
        elapsed = _elapsed_ms(start, first.get(stage))
        if elapsed is not None:
            milestones[stage] = {"first_at": _utc(first[stage]), "elapsed_ms": elapsed}

    intervals = []
    for event_pair in local.get("correlated_timings", []):
        record = {k: v for k, v in event_pair.items() if k != "latest_pair"}
        if pair := event_pair.get("latest_pair"):
            record["latest_pair"] = {
                "start_at": _utc(pair["start"]),
                "end_at": _utc(pair["end"]),
                "elapsed_ms": _elapsed_ms(pair["start"], pair["end"]),
            }
        intervals.append(record)
    coverage = {
        "scope": "Committed mission events only. Unobserved activity and events lost before storage have unknown coverage."
    }
    if active:
        coverage.update(
            gateway_dropped_since_startup=fleet.recorder.status()["dropped"],
            drop_count_scope="All robots and missions in the active gateway process, as read at collection.",
        )
    return {
        "mission_id": mission,
        "robot_id": robot,
        "collection_coverage": coverage,
        "transport_mode": mode,
        "transport_basis": basis,
        "simulated_events_recorded": any(
            kind.startswith("simulated_") for kind in local["counts"]
        ),
        "time_basis": "UTC gateway event timestamps. Elapsed times measure only the named recorded endpoints.",
        "mission_start_at": _utc(start),
        "last_event_at": _utc(max(local["last_seen"].values(), default=None)),
        "start_to_first_milestone": milestones,
        "pairing": "All mission/robot events. Each pair requires one ordered start and end with the same recorded request or revision ID. Unpaired endpoints have unknown elapsed time.",
        "request_intervals": intervals,
    }


async def collect_handoff_context(
    fleet, robot_id, mission_id, *, include_private: bool
) -> dict:
    """Read scoped telemetry and, with a robot grant, prior operator-selected evidence."""
    evidence = {}
    gaps = []
    try:
        local, cloud = await fleet.recorder.drill_metrics(mission_id, robot_id)
    except (TimeoutError, OSError, sqlite3.Error):
        evidence["A1"] = {"database": "local SQLite", "status": "snapshot unavailable"}
        evidence["A2"] = {
            "database": "ClickHouse",
            "status": "archive comparison unavailable",
        }
        gaps.append("The local mission event snapshot is unavailable.")
    else:
        counts = _counts(local)
        evidence["A11"] = mission_timing_evidence(fleet, mission_id, robot_id, local)
        first, last = local["first_seen"], local["last_seen"]
        started_at = first.get("mission_started")
        last_event_at = max(last.values(), default=None)
        evidence["A1"] = {
            "database": "local SQLite",
            "mission_id": mission_id,
            "robot_id": robot_id,
            "first_event_at": _utc(min(first.values(), default=None)),
            "last_event_at": _utc(last_event_at),
            "start_to_last_event_ms": _elapsed_ms(started_at, last_event_at),
            "event_count": sum(counts.values()),
            "counts": counts,
            "export_acknowledged_rows": local["exported_rows"],
        }
        evidence["A2"] = {"database": "ClickHouse", "status": cloud["status"]}
        if cloud["status"] == "queried":
            evidence["A2"].update(
                counts=_counts(cloud), counts_match_local=cloud["counts_match_local"]
            )
            if not cloud["counts_match_local"]:
                gaps.append(
                    "The cutoff-scoped archive counts differ from the local event counts."
                )
        else:
            gaps.append(
                "The ClickHouse archive has no independent count for this snapshot."
            )
        evidence["A3"] = {
            "source": "Local recorded milestones",
            "timezone": "UTC",
            "stages": {
                kind: {
                    "first_at": _utc(first[kind]),
                    "last_at": _utc(last[kind]),
                    "start_to_first_ms": _elapsed_ms(started_at, first[kind]),
                }
                for kind in TIMELINE_KINDS
                if kind in counts
            },
            "last_status_events_utc": {
                kind: _utc(last[kind])
                for kind in sorted(counts)
                if kind.startswith(("camera_", "tracking_", "relay_", "driver_"))
            },
            "simulated_map": local["operational_metrics"]["simulated_map"],
            "control": local["operational_metrics"]["control"],
        }
        if include_private:
            evidence["A4"] = _milestones(local["timeline"], _utc(started_at))
            evidence["A9"] = _references(local["timeline"], counts)
        if not counts:
            gaps.append("No local events were recorded for this mission and robot.")
        elif counts.get("simulated_person_found") and not counts.get(
            "simulated_person_reported"
        ):
            gaps.append(
                "A simulated find was recorded without a recorded simulated report."
            )
    if include_private:
        try:
            evidence.update(
                await asyncio.to_thread(
                    _notebook_records, fleet.recorder.db, mission_id, robot_id
                )
            )
        except (sqlite3.Error, OSError):
            gaps.append("Private mission notebook records are unavailable.")
        else:
            if not evidence["A6"]["objective"]:
                gaps.append(
                    "No operator objective was recorded in the mission notebook."
                )
            if not evidence.get("A7", {}).get("total_notes_with_field"):
                gaps.append(
                    "No operator-submitted conversation outcome was recorded in the notebook."
                )
            if not any(
                n.get("prior_model_frame_interpretation")
                for n in evidence.get("A8", {}).get("notes", [])
            ):
                gaps.append(
                    "The sampled notebook records contain no separately attributable frame description."
                )
    evidence["A5"] = {"scope": "Gaps in the available mission records", "gaps": gaps}
    return evidence
