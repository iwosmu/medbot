export function utcStamp(value) {
  if (typeof value !== "string" || !value) return "";
  // The SQLite and ClickHouse fields are UTC, including when serialized without an offset.
  const stamp = value.replace(" ", "T");
  const millis = Date.parse(/(?:Z|[+-]\d\d:\d\d)$/.test(stamp) ? stamp : stamp + "Z");
  return Number.isFinite(millis) ? new Date(millis).toISOString() : "";
}

export function activityTime(value) {
  const stamp = utcStamp(value);
  const time = document.createElement("time");
  if (stamp) time.dateTime = stamp;
  time.textContent = stamp ? stamp.replace("T", " ").replace("Z", " UTC") : "—";
  return time;
}

export function intervalText(milliseconds) {
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return "";
  const total = Math.round(milliseconds);
  const minutes = Math.floor(total / 60000);
  const seconds = (total % 60000) / 1000;
  return (minutes ? minutes + " min " : "") + seconds + " s";
}

export function activityTiming(event, missionStart) {
  const fields = [];
  // Frozen reviews store their start separately. Live rows already have a mission offset.
  const offset = event.mission_elapsed_ms ?? (Date.parse(utcStamp(event.captured_at)) - Date.parse(utcStamp(missionStart)));
  const elapsed = intervalText(offset);
  if (elapsed) fields.push(elapsed + " from mission start");
  const measured = intervalText(event.duration_ms);
  if (measured) {
    const label = {
      reference_returned: "Web lookup",
      handoff_ready: "Gemini generation",
      camera_clip_saved: "Clip length",
      position_observed: "Sample age",
      position_estimated: "Sample age",
    }[event.kind] || "Duration";
    fields.push(label + " " + measured);
  }
  if (event.correlation_id && ["reference_requested", "reference_returned", "handoff_requested",
    "handoff_generation_started", "handoff_ready", "handoff_reviewed", "handoff_acknowledged"].includes(event.kind))
    fields.push("Request " + event.correlation_id);
  return fields.join(" · ");
}
