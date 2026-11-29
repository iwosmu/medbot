"""Checks for measured timings and attributed submissions in mission reports."""

import json
import sqlite3
from types import SimpleNamespace

from medbot import fleet_notes
from medbot.fleet_events import FleetRecorder
from medbot.fleet_handoff_context import collect_handoff_context, submitted_accounts


async def test_pairs_use_full_scoped_ledger_and_historical_transport(tmp_path):
    recorder = FleetRecorder(tmp_path / "ledger")
    # The gateway has since restarted. A different active link must not relabel this mission.
    fleet = SimpleNamespace(recorder=recorder, missions={"cerber": "next"})
    await recorder.start()
    try:
        rows = []

        def event(
            kind,
            second,
            ref=None,
            *,
            mission="mission",
            robot="cerber",
            source="gateway",
        ):
            rows.append(
                {
                    "event_id": str(len(rows)),
                    "mission_id": mission,
                    "robot_id": robot,
                    "kind": kind,
                    "source": source,
                    "source_session": "s",
                    "correlation_id": ref,
                    "captured_at": f"2026-11-29 11:00:{second:02d}.125",
                }
            )

        event("mission_started", 0, source="simulator")
        event("simulated_person_found", 3)
        # Only the otherwise unsampled middle request is complete.
        for i in range(7):
            event("reference_requested", i + 1, f"request-{i}")
            event(
                "reference_returned", i + 8, "request-3" if i == 3 else f"unrelated-{i}"
            )
        event("handoff_ready", 17, "one")
        event("handoff_reviewed", 20, "one")
        event("handoff_acknowledged", 22, "one")
        event("handoff_reviewed", 31, "duplicate")
        event("handoff_reviewed", 32, "duplicate")
        event("handoff_acknowledged", 33, "duplicate")
        event("handoff_reviewed", 36, "reversed")
        event("handoff_acknowledged", 34, "reversed")
        event("handoff_acknowledged", 38)  # Older records lack a revision.
        event("handoff_reviewed", 39, "new-revision")
        event("handoff_acknowledged", 42, "one", mission="another")
        event("handoff_reviewed", 43, "one", robot="cerber-02")
        recorder._store(rows)
        context = await collect_handoff_context(
            fleet, "cerber", "mission", include_private=False
        )
        evidence = context["A11"]
        assert evidence["transport_mode"] == "simulated"
        assert evidence["simulated_events_recorded"]
        assert evidence["last_event_at"] == "2026-11-29T11:00:39.125Z"
        assert (
            evidence["start_to_first_milestone"]["simulated_person_found"]["elapsed_ms"]
            == 3000
        )
        assert "incident_created" not in evidence["start_to_first_milestone"]
        intervals = {
            (row["from_kind"], row["to_kind"]): row
            for row in evidence["request_intervals"]
        }
        research = intervals["reference_requested", "reference_returned"]
        assert (research["from_count"], research["to_count"], research["paired"]) == (
            7,
            7,
            1,
        )
        assert research["latest_pair"]["elapsed_ms"] == 7000
        receipt = intervals["handoff_reviewed", "handoff_acknowledged"]
        assert (receipt["from_count"], receipt["to_count"], receipt["paired"]) == (
            5,
            4,
            1,
        )
        assert receipt["latest_pair"]["elapsed_ms"] == 2000
        assert (
            receipt["latest_approval"]["receipt_status"]
            == "no_linked_readback_recorded"
        )
        assert "latest_pair" not in intervals["handoff_requested", "handoff_ready"]

        old = await collect_handoff_context(
            fleet, "cerber", "another", include_private=False
        )
        assert old["A11"]["transport_mode"] == "unknown"
        assert old["A11"]["mission_start_at"] is None
        assert old["A11"]["start_to_first_milestone"] == {}
    finally:
        await recorder.stop()


def test_repeat_submissions_do_not_hide_an_earlier_different_account():
    with sqlite3.connect(":memory:") as db:
        db.execute(fleet_notes.TABLE)
        submissions = ["A", "B", "C", "C", "C", "C", "C"]
        for i, account in enumerate(submissions):
            db.execute(
                "INSERT INTO mission_notes(mission,robot,created_at,periodic,fingerprint,inputs)"
                " VALUES(?,?,?,0,?,?)",
                (
                    "m",
                    "r",
                    f"2026-11-29T06:15:0{i}Z",
                    str(i),
                    json.dumps({"conversation_outcome": account}),
                ),
            )
        selection = submitted_accounts(db, "m", "r")
        earlier, latest = (
            next(item for item in selection["notes"] if item[flag])
            for flag in ("last_earlier_distinct_submission", "latest_submission")
        )
        assert earlier["operator_submitted_account"] == "B" and earlier["note_id"] == 2
        assert latest["operator_submitted_account"] == "C" and latest["note_id"] == 7
        assert selection["total_notes_with_field"] == len(submissions)
        # Exercise the provider's per-record byte limit without losing the two latest accounts.
        db.executemany(
            "UPDATE mission_notes SET inputs=? WHERE id=?",
            [
                (json.dumps({"conversation_outcome": str(i) + "\x01" * 399}), i)
                for i in range(1, 8)
            ],
        )
        bounded = submitted_accounts(db, "m", "r")
        assert [note["note_id"] for note in bounded["notes"]] == [1, 6, 7]
        assert len(json.dumps(bounded, ensure_ascii=False).encode()) <= 8192
