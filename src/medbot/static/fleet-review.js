import { activityTime, activityTiming, intervalText } from "./fleet-activity.js";
import { citedEvidence } from "./fleet-citations.js";

const $ = (id) => document.getElementById(id);
const el = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
const kindText = (kind) => { const text = String(kind).replaceAll("_", " "); return text.charAt(0).toUpperCase() + text.slice(1); };

export function mountMissionReview({ read, post, notebook, onFinished }) {
  let id = null, controller, visible = false, latest = 0, busy = false, reports = {};
  const path = (suffix) => "/api/fleet/" + encodeURIComponent(id) + "/drill/" + suffix;
  const status = (message) => { $("review-status").textContent = message; };

  function showTimeline(box, evidence) {
    const timeline = evidence?.T2;
    if (!Array.isArray(timeline?.events) || !timeline.events.length) return;
    const details = el("details", "");
    const list = el("ol", "");
    details.append(el("summary", "Mission timeline (UTC)"));
    for (const event of timeline.events) {
      const row = el("li", "");
      row.append(activityTime(event.captured_at), " " + kindText(event.kind));
      const timing = activityTiming(event, evidence.T1?.first_seen?.mission_started);
      if (timing) row.append(", " + timing);
      if (event.kind === "camera_clip_saved" && /^[a-f0-9]{32}$/.test(event.correlation_id || "")
          && Date.now() - Date.parse(event.captured_at) < 24 * 3600_000) {
        const link = el("a", "Play clip");
        link.href = "/api/fleet/" + encodeURIComponent(id) + "/clips/" + event.correlation_id;
        link.target = "_blank";
        link.rel = "noopener";
        row.append(" ", link);
      }
      list.append(row);
    }
    details.append(list);
    if (timeline.omitted_events) details.append(el("small", timeline.omitted_events + " more events in the database"));
    box.append(details);
  }

  function venueReferences(box, evidence) {
    const lookup = evidence?.R0;
    if (!lookup) return;
    const details = el("details", "");
    details.append(el("summary", "Venue sources from the mission"));
    if (lookup.status === "no_saved_lookup") {
      details.append(el("p", "No venue sources saved for this mission."));
    } else {
      details.append(el("p", [lookup.venue, lookup.berlin_calendar_date && "date in Berlin " + lookup.berlin_calendar_date,
        lookup.retrieved_at && "Tavily search " + lookup.retrieved_at].filter(Boolean).join(", ")));
      function sourceLink(parent, title, url) {
        if (!/^https?:\/\//i.test(url)) return;
        const a = el("a", title);
        a.href = url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        parent.append(a);
      }
      const schedule = lookup.schedule_check;
      if (schedule) {
        const state = {matched: "The organizer lists this date", no_match: "The organizer page has no entry for this date",
          unavailable: "The organizer page did not load"}[schedule.status];
        const row = el("p", (state || "Schedule checked") + ": ");
        sourceLink(row, schedule.venue_scope || "Organizer page", schedule.url);
        details.append(row);
      }
      for (const [id, source] of Object.entries(evidence)) {
        if (!/^R[1-5]$/.test(id)) continue;
        const row = el("p", id + " ");
        sourceLink(row, source.title || source.url, source.url);
        details.append(row);
        if (source.quoted_excerpt) details.append(el("blockquote", source.quoted_excerpt));
        if (source.page_publication_date) details.append(el("small", "Published " + source.page_publication_date));
      }
    }
    box.append(details);
  }
  function reportCopy(box, data, mission = data?.mission_id) {
    if (!data?.summary) return;
    const objective = data.evidence?.N0?.objective;
    if (objective) box.append(el("strong", "Objective"), el("p", objective));
    box.append(el("p", data.summary));
    if (data.outcome) {
      const outcomeLabels = {met: "Met", partly_met: "Partly met", not_met: "Not met", unknown: "Unknown"};
      box.append(el("strong", "Result: " + (outcomeLabels[data.outcome.status] || "Unknown")));
      if (data.outcome.assessment) box.append(el("p", data.outcome.assessment));
    }
    for (const [label, values] of [["What went well", data.strengths], ["Gaps", data.gaps], ["Next time", data.improvements], ["Limits of the evidence", data.unknowns]]) {
      if (!values?.length) continue;
      const list = el("ul", "");
      for (const value of values) list.append(el("li", value));
      box.append(el("strong", label), list);
    }
    const ids = data.source_ids || [];
    box.append(el("small", [data.model, ids.length ? "Evidence: " + ids.join(", ") : ""].filter(Boolean).join(". ")));
    const revision = data.evidence?.H1?.revision_id;
    if (revision && mission) box.append(citedEvidence({
      robot: id, revision, mission, read, signal: controller.signal, title: "Handoff evidence",
    }));
    const ledger = data.evidence?.T1, archive = data.evidence?.C1;
    if (ledger?.counts) {
      const details = el("details", ""), list = el("ul", "");
      details.append(el("summary", "Mission events"));
      for (const [kind, count] of Object.entries(ledger.counts)) {
        list.append(el("li", kindText(kind) + ": " + count));
      }
      const counts = Object.values(ledger.counts);
      const total = counts.reduce((sum, n) => sum + n, 0);
      details.append(el("p", "Local log at finish: " + total + " events, " + counts.length + " types"));
      if (archive?.status === "queried" && archive.counts) {
        const archived = Object.values(archive.counts);
        details.append(el("p", "ClickHouse at finish: " + archived.reduce((sum, n) => sum + n, 0) + " events, " + archived.length + " types"));
      }
      details.append(el("p", "Sent to ClickHouse by review: " + ledger.exported_rows),
        el("p", "ClickHouse at review: " + (archive?.status || "unknown")), list);
      if (typeof archive?.counts_match_local === "boolean") {
        details.append(el("p", archive.counts_match_local
          ? "ClickHouse and local counts match."
          : "ClickHouse and local counts differ."));
      }
      box.append(details);
    }
    const timing = data.evidence?.T3;
    if (timing?.request_intervals?.length) {
      const details = el("details", ""), list = el("ul", "");
      details.append(el("summary", "Measured intervals"));
      for (const phase of timing.request_intervals) {
        if (!phase.from_count && !phase.to_count) continue;
        const row = el("li", "From " + phase.from_kind.replaceAll("_", " ") + " to " + phase.to_kind.replaceAll("_", " ") + ".");
        if (phase.latest_pair) row.append(" Last " + intervalText(phase.latest_pair.elapsed_ms) + ", ", activityTime(phase.latest_pair.start_at), " to ", activityTime(phase.latest_pair.end_at), ".");
        row.append(" " + phase.paired + " matched, " + phase.from_count + " starts, " + phase.to_count + " ends.");
        if (phase.latest_approval) {
          const receipt = {operator_readback_recorded: "read-back recorded",
            no_linked_readback_recorded: "no read-back"}[phase.latest_approval.receipt_status];
          row.append(" Last approval: " + (receipt || "read-back unknown") + ".");
        }
        list.append(row);
      }
      if (list.children.length) { details.append(list); box.append(details); }
    }
    showTimeline(box, data.evidence);
    const notes = Object.entries(data.evidence || {}).filter(([id]) => /^N[1-9][0-9]*$/.test(id));
    if (notes.length) {
      const details = el("details", "");
      details.append(el("summary", "Notes used in this review"));
      for (const [id, note] of notes) {
        const entry = el("p", [id, note.created_at, note.status].filter(Boolean).join(", "));
        details.append(entry);
        if (note.operator_reported_conversation_outcome)
          details.append(el("blockquote", note.operator_reported_conversation_outcome));
        if (note.draft_summary) details.append(el("p", note.draft_summary));
      }
      box.append(details);
    }
    venueReferences(box, data.evidence);
  }
  function paint() {
    const consent = $("review-consent").checked;
    $("review-finish").disabled = busy || !consent || !!reports.after_action?.summary;
    $("review-finish").textContent = reports.finished
      ? reports.after_action?.summary ? "Mission reviewed" : "Retry review"
      : "Finish mission and review";
    const result = $("review-result");
    result.replaceChildren();
    reportCopy(result, reports.after_action);
    const list = $("review-history-list");
    list.replaceChildren();
    for (const previous of reports.previous || []) {
      const detail = el("details", ""), name = el("summary", previous.finished_at || previous.mission_id);
      detail.append(name);
      if (previous.after_action?.summary) {
        reportCopy(detail, previous.after_action, previous.mission_id);
      } else {
        const retry = el("button", "Review this mission");
        retry.type = "button";
        retry.disabled = busy || !consent;
        retry.onclick = () => finish(previous.mission_id);
        detail.append(retry);
      }
      list.append(detail);
    }
    $("review-history").hidden = !list.children.length;
  }
  async function load() {
    if (!id || !visible || busy) return;
    const sequence = ++latest, signal = controller.signal;
    try {
      const data = await read(path("reports"), { signal });
      if (signal.aborted || sequence !== latest) return;
      reports = data;
      if (data.finished) {
        notebook.finished();
        onFinished();
      }
      paint();
    } catch (e) {
      if (!signal.aborted && sequence === latest) status(e.message);
    }
  }
  async function finish(missionId) {
    if (!id || busy || !$("review-consent").checked) return;
    const signal = controller.signal;
    ++latest;
    if (!missionId) notebook.pauseForReview();
    busy = true;
    paint();
    status("Gemini is reviewing the mission…");
    try {
      await post(path("finish"), { drill_consent: true, ...(missionId ? {mission_id: missionId} : {}) }, signal);
      if (!signal.aborted) {
        if (!missionId) {
          notebook.finished();
          onFinished();
        }
        status("Review saved.");
      }
    } catch (e) {
      if (!signal.aborted) status(e.message);
    } finally {
      if (!signal.aborted) {
        busy = false;
        paint();
        await load();
        if (!missionId) void notebook.refresh();
      }
    }
  }
  $("review-finish").onclick = () => finish();
  $("review-consent").onchange = paint;
  return {
    setSite(next) {
      if (next === id) return;
      controller?.abort();
      controller = new AbortController();
      id = next;
      reports = {};
      busy = false;
      $("review-work").hidden = !id;
      $("review-scope").hidden = !!id;
      $("review-consent").checked = false;
      status("");
      paint();
      void load();
    },
    setVisible(next) {
      visible = next;
      if (visible) void load();
    },
  };
}
