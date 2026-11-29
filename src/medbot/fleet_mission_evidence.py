"""Measure operational intervals across the committed mission ledger."""

import json
from itertools import groupby
from operator import itemgetter

# Pair only records written for the same request or handoff revision. Map finds,
# reported conversations and camera clips have no shared encounter identifier.
INTERVALS = (
    ("reference_requested", "reference_returned"),
    ("handoff_requested", "handoff_ready"),
    ("handoff_generation_started", "handoff_ready"),
    ("handoff_ready", "handoff_reviewed"),
    ("handoff_reviewed", "handoff_acknowledged"),
)


def correlated_timings(db, mission_id, robot_id, timeline):
    """Count complete pairs across all events, keeping one recent example per phase."""
    stages = sorted({stage for pair in INTERVALS for stage in pair})
    rows = db.execute(
        """WITH scoped AS (
               SELECT json_extract(body,'$.correlation_id') AS ref,
                      json_extract(body,'$.kind') AS kind, captured_at
               FROM events WHERE mission_id=? AND json_extract(body,'$.robot_id')=?
           )
           SELECT ref,kind,count(*),min(captured_at) FROM scoped
           WHERE kind IN (SELECT value FROM json_each(?))
           GROUP BY ref,kind ORDER BY ref,kind""",
        (mission_id, robot_id, json.dumps(stages)),
    )
    results = [
        {
            "from_kind": start,
            "to_kind": end,
            "from_count": 0,
            "to_count": 0,
            "paired": 0,
        }
        for start, end in INTERVALS
    ]
    # The timeline retains the most recent approval in capture/row order. An
    # older revision's read-back cannot settle a later approved handoff.
    latest_approval = next(
        (
            row
            for row in reversed(timeline["events"])
            if row["kind"] == "handoff_reviewed"
        ),
        None,
    )
    for ref, group in groupby(rows, key=itemgetter(0)):
        endpoints = {kind: (n, at) for _, kind, n, at in group}
        for result in results:
            starts, start = endpoints.get(result["from_kind"], (0, None))
            ends, end = endpoints.get(result["to_kind"], (0, None))
            result["from_count"] += starts
            result["to_count"] += ends
            # A duplicated endpoint, missing ID, or reversed clock is ambiguous.
            paired = bool(ref) and starts == ends == 1 and start <= end
            if paired:
                result["paired"] += 1
                if "latest_pair" not in result or end >= result["latest_pair"]["end"]:
                    result["latest_pair"] = {"start": start, "end": end}
            if (
                result["to_kind"] == "handoff_acknowledged"
                and latest_approval
                and ref == latest_approval.get("correlation_id")
            ):
                if paired:
                    state = "operator_readback_recorded"
                elif ref and starts == 1 and not ends:
                    state = "no_linked_readback_recorded"
                else:
                    state = "unknown_revision_link_or_order"
                result["latest_approval"] = {
                    "approved_event_at": latest_approval["captured_at"],
                    "receipt_status": state,
                }
    return results
