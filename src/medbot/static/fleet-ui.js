import { citedEvidence, missionEvidenceLabels } from "./fleet-citations.js";
import { describeLocation, describeMatch, mountVenueLocation } from "./fleet-venue.js";
import { mountMissionReview } from "./fleet-review.js";
import { activityTime, activityTiming, intervalText } from "./fleet-activity.js";
import { mountFleetCamera } from "./fleet-camera.js";
import { mountMissionNotebook } from "./fleet-notebook.js";

const $ = (id) => document.getElementById(id);
const sites = new Map();
let site,
  epoch = 0,
  authVersion = 0,
  switching = false,
  authBusy = false;
let granted = false,
  pending = false,
  controller = new AbortController();
let refreshing = false, refreshTimer;
let missionFinished = null;
let draftId = null,
  approvedStamp, approvedRevision, historyCursor, historyVersion = 0, readbackBusy = false,
  approvalBusy = false,
  approvalVersion = 0;
let trialRequest = 0,
  stationTimer,
  trackingTimer;
const endpoint = (id, suffix) => "/api/fleet/" + encodeURIComponent(id) + "/" + suffix;
const authPath = (id, suffix) => "/api/auth/robots/" + encodeURIComponent(id) + "/" + suffix;
const valid = (token) => token === epoch && !switching;
const element = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
function notice(id, message = "", error = false) {
  $(id).textContent = message;
  $(id).classList.toggle("error", error);
}
async function read(path, options = {}) {
  const response = await fetch(path, { credentials: "same-origin", cache: "no-store", ...options });
  if (response.status === 401) {
    window.location.replace("/login");
    throw new Error("Medic sign-in expired.");
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    const msg =
      typeof problem.detail === "string"
        ? problem.detail
        : "Request failed (" + response.status + ").";
    throw Object.assign(new Error(msg), { status: response.status });
  }
  return response.json();
}
const post = (path, data, signal) =>
  read(path, {
    method: "POST",
    signal,
    ...(data === undefined
      ? {}
      : {
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        }),
  });
const camera = mountFleetCamera(() => notebook.selectionChanged());
const notebook = mountMissionNotebook({
  read, post, encode: (blob) => base64File(blob),
  selectedImage() {
    const still = camera.selectedFrame();
    if (still) return still;
    const upload = $("frame").files[0];
    return upload && { blob: upload, source: "upload", label: "Uploaded scene photo" };
  },
});
const venue = mountVenueLocation(
  (coordinates, signal, robot) => post(endpoint(robot, "research"), coordinates, signal),
  (result, message, error) => {
    renderSources(result);
    notice("research-status", message, error);
  },
);
const review = mountMissionReview({ read, post, notebook, onFinished: closeHandoff });

function closeHandoff() {
  if (missionFinished) return;
  missionFinished = true;
  draftId = null;
  $("approve-brief").hidden = true;
  $("readback-confirm").checked = false;
  $("brief-result").replaceChildren();
  notice("brief-status");
  paintAccess();
}

function selectTab(id) {
  venue.setVisible(id === "venue" && !document.hidden && !switching);
  review.setVisible(id === "events");
  for (const b of $("tabs").querySelectorAll("button")) {
    const selected = b.getAttribute("aria-controls") === id;
    b.setAttribute("aria-selected", String(selected));
    b.tabIndex = selected ? 0 : -1;
    $(b.getAttribute("aria-controls")).hidden = !selected;
  }
  if (id === "events" && site) void loadTrials();
  if (id === "brief" && site) {
    void refresh();
    void notebook.refresh();
  }
}
for (const tab of $("tabs").querySelectorAll("button")) {
  tab.onclick = () => selectTab(tab.getAttribute("aria-controls"));
  tab.onkeydown = (e) => {
    const list = Array.from($("tabs").children);
    const i = list.indexOf(tab);
    const next = {
      ArrowLeft: (i + list.length - 1) % list.length,
      ArrowRight: (i + 1) % list.length,
      Home: 0,
      End: list.length - 1,
    }[e.key];
    if (next !== undefined) {
      e.preventDefault();
      list[next].focus();
      list[next].click();
    }
  };
}
function setBusyNav() {
  for (const b of $("sites").children) b.disabled = switching || authBusy;
}
function paintAccess() {
  const busy = switching || authBusy || !site;
  $("challenge").hidden = granted || pending;
  $("challenge").disabled = busy;
  $("verify").hidden = !pending;
  for (const input of $("verify").elements) input.disabled = busy;
  $("disconnect").hidden = !granted && !pending;
  $("disconnect").disabled = busy;
  const planner = $("planning-link");
  planner.hidden = busy || !granted;
  if (planner.hidden) {
    planner.removeAttribute("href");
  } else {
    planner.href = site.robot_id === "cerber" ? "/panel" : "/panel?site=" + encodeURIComponent(site.robot_id);
  }
  notebook.setSite(granted && !switching ? site?.robot_id : null, site?.robot_id === "cerber" && !site.simulated);
  review.setSite(granted && !switching ? site?.robot_id : null);
  camera.setSite(granted && !switching ? site : null);
  $("handoff-history").hidden = !granted || switching;
  $("brief-form").hidden = missionFinished !== false;
  $("brief-closed").hidden = missionFinished !== true;
  $("readback-work").hidden = missionFinished !== false || !granted || switching || !approvedRevision || !!approvedRevision.receipt;
  $("record-readback").disabled = missionFinished !== false || busy || readbackBusy || !$("readback-confirm").checked;
  $("control-intro").textContent = granted
    ? "Open the planning panel to operate " + site.name + "."
    : "Verify this robot to open its planning controls and mission notes.";
  setBusyNav();
}
function siteLabel(s) {
  if (s.robot_id !== "cerber") return s.location || s.name;
  if (!s.planning_map_name) return "Station planning scene";
  return s.planning_map_label || s.planning_map_name;
}
function renderSites() {
  $("sites").replaceChildren();
  for (const s of sites.values()) {
    const b = element("button", "");
    b.type = "button";
    b.className = "site-item";
    b.setAttribute("aria-pressed", String(s.robot_id === site?.robot_id));
    const machine = element("span", s.name);
    machine.className = "machine";
    const location = element("span", siteLabel(s));
    location.className = "location";
    b.append(
      machine,
      location,
      element("small", s.simulated ? "Simulated robot" : "Physical robot"),
    );
    b.onclick = () => void selectSite(s);
    $("sites").append(b);
  }
  setBusyNav();
}
function renderSources(data) {
  $("research-result").hidden = !data;
  $("sources").replaceChildren();
  const context = data?.location_context;
  const scope = $("research-context");
  scope.textContent = context ? describeLocation(context) : data ? "Coordinate source unavailable." : "";
  const match = describeMatch(context);
  if (match) {
    scope.append(element("span", " · " + match + " "));
    if (context.source_url?.startsWith("https://")) {
      const link = element("a", "Place reference");
      Object.assign(link, {href:context.source_url,target:"_blank",rel:"noopener noreferrer"});
      scope.append(link);
    }
  }
  const summary = $("research-summary");
  summary.replaceChildren();
  if (data?.summary?.text) {
    summary.append(element("p", data.summary.text));
    const ids = new Set((data.sources || []).map(source => source.id));
    for (const id of data.summary.source_ids || []) {
      if (!ids.has(id)) continue;
      const link = element("a", id);
      link.href = "#venue-source-" + encodeURIComponent(id);
      summary.append(link, " ");
    }
  }
  const retrieved = Date.parse(data?.retrieved_at);
  const details = [];
  if (data?.calendar_date) details.push("Berlin calendar date " + data.calendar_date);
  if (Number.isFinite(retrieved)) {
    details.push("Tavily retrieved sources at " + new Date(retrieved).toLocaleString(undefined, {
      timeZone: "Europe/Berlin", timeZoneName: "short",
    }));
  }
  if (data?.unavailable_categories?.length)
    details.push("Search unavailable for " + data.unavailable_categories.join(", "));
  $("research-time").textContent = details.join(" · ");
  const section = $("venue-schedule");
  section.replaceChildren();
  const schedule = data?.schedule;
  section.hidden = !schedule;
  if (schedule) {
    const heading = element("h3", "Organizer schedule for " + schedule.date);
    if (schedule.source_id) heading.id = "venue-source-" + encodeURIComponent(schedule.source_id);
    section.append(heading);
    section.append(element("p", schedule.scope));
    if (schedule.status === "matched") {
      for (const excerpt of schedule.excerpts) section.append(element("p", excerpt));
      if (schedule.verification_method === "publisher_direct_after_tavily")
        section.append(element("small", "Tavily found venue sources. The date was verified directly on the organizer’s website."));
      section.append(element("small", "Scheduled by the organizer. On-site conditions need confirmation."));
    } else {
      section.append(element("p", schedule.status === "no_match"
        ? "No listing with this date was identified on the checked calendar."
        : "The calendar could not be read. Open the organizer’s page to check."));
    }
    if (schedule.url?.startsWith("https://")) {
      const link = element("a", [schedule.source_id, "Open organizer calendar"].filter(Boolean).join(" · "));
      Object.assign(link, { href: schedule.url, target: "_blank", rel: "noopener noreferrer" });
      section.append(link);
    }
  }
  for (const s of data?.sources ?? []) {
    if (s.category === "schedule" && schedule?.source_id === s.id) continue;
    let url;
    try {
      url = new URL(s.url);
    } catch {
      continue;
    }
    if (!["http:", "https:"].includes(url.protocol)) continue;
    const link = element("a", s.title);
    link.href = url.href;
    link.rel = "noopener noreferrer";
    link.target = "_blank";
    const li = element("li", "");
    if (s.id) li.id = "venue-source-" + encodeURIComponent(s.id);
    li.append(
      link,
      element("small", [s.id, s.kind, url.hostname, s.published_at && "Page published " + s.published_at].filter(Boolean).join(" · ")),
      element("p", s.snippet),
    );
    $("sources").append(li);
  }
}
function axisText(sample) {
  return ["x", "y", "z"]
    .filter((axis) => Number.isFinite(sample[axis]))
    .map((axis) => axis.toUpperCase() + " " + sample[axis].toFixed(2) + " m")
    .join(" · ");
}
function showStation(sample) {
  clearTimeout(stationTimer);
  const panel = $("station-sample");
  panel.hidden = true;
  $("station-axes").textContent = "";
  $("station-time").textContent = "";
  if (
    !sample ||
    sample.frame !== "gateway" ||
    !["x", "y", "z"].every((axis) => Number.isFinite(sample[axis]))
  )
    return;
  const measured = new Date(sample.measured_at);
  if (!Number.isFinite(measured.getTime())) return;
  $("station-time").dateTime = measured.toISOString();
  $("station-time").textContent = measured.toISOString().replace("T", " ").replace("Z", " UTC");
  $("station-axes").textContent = axisText(sample);
  panel.hidden = false;
  // The gateway's live sample expires within five seconds. A failed refresh must not leave it onscreen.
  stationTimer = setTimeout(() => showStation(null), 5000);
}
const trackingLabels = { robot_odometry: "Robot odometry", phone_arkit: "Phone ARKit" };
function showTracking(sources) {
  clearTimeout(trackingTimer);
  const panel = $("native-tracking"),
    list = $("native-sources");
  list.replaceChildren();
  panel.hidden = true;
  for (const [key, label] of Object.entries(trackingLabels)) {
    const sample = sources?.[key];
    if (!sample) continue;
    const row = element("p", label + " · " + sample.state);
    const fields = [];
    if (Number.isFinite(sample.age_s)) fields.push("Sample age " + sample.age_s.toFixed(1) + " s");
    if (granted && sample.pose) {
      fields.push("Estimated in station map · " + axisText(sample.pose));
      if (Number.isFinite(sample.pose.heading))
        fields.push("Heading " + ((sample.pose.heading * 180) / Math.PI).toFixed(0) + "°");
    }
    if (fields.length) row.append(element("small", fields.join(" · ")));
    list.append(row);
    panel.hidden = false;
  }
  if (!panel.hidden) trackingTimer = setTimeout(() => showTracking(null), 5000);
}
function telemetryDetail(ev) {
  const fields = [];
  if (ev.kind === "drive_commanded") {
    const axes = ["vx", "vy", "yaw"].filter((k) => Number.isFinite(ev[k]));
    if (axes.length)
      fields.push("Joystick " + axes.map((k) => k + " " + ev[k].toFixed(2)).join(" / "));
  }
  if (ev.kind === "simulated_position" || ev.kind === "position_observed") {
    const pos = axisText(ev);
    if (pos)
      fields.push(
        (ev.kind === "simulated_position" ? "Simulated " : "Observed · gateway frame ") + pos,
      );
  }
  if (ev.kind === "position_estimated") {
    fields.push(
      [trackingLabels[ev.source] || "Station tracking", "estimated", axisText(ev)]
        .filter(Boolean)
        .join(" · "),
    );
  }
  if (Number.isFinite(ev.frame_count))
    fields.push(
      ev.frame_count + (ev.kind === "camera_stream_sample" ? " decoded frames" : " frames"),
    );
  if (Number.isFinite(ev.width) && Number.isFinite(ev.height))
    fields.push(ev.width + " × " + ev.height + " px");
  const timing = activityTiming(ev);
  if (timing) fields.push(timing);
  return fields.join(" · ");
}
function renderEvents(data) {
  const status = data.telemetry || {};
  $("export-status").textContent = status.storage_error
    ? "Local recording error."
    : status.upload_error
      ? "ClickHouse export delayed. Local events are visible below."
      : status.clickhouse_configured
        ? "ClickHouse configured · " +
          (status.exported_this_process || 0) +
          " events exported this process."
        : "Events recorded locally. ClickHouse export is not configured.";
  $("event-list").replaceChildren();
  for (const ev of (data.events || []).slice(-25).reverse()) {
    const li = element("li", "");
    const time = activityTime(ev.captured_at);
    const desc = String(ev.kind).replaceAll("_", " ");
    const body = element("span", desc);
    const details = telemetryDetail(ev);
    if (details) body.append(element("small", details));
    li.append(time, body);
    $("event-list").append(li);
  }
}
function revokeUI() {
  if (granted) {
    ++authVersion;
    draftId = null;
    $("approve-brief").hidden = true;
    $("brief-result").replaceChildren();
    $("brief-form").reset();
    notice("brief-status");
  }
  granted = pending = false;
  ++historyVersion;
  readbackBusy = false;
  $("handoff-history").open = false;
  $("handoff-revisions").replaceChildren();
  $("readback-confirm").checked = false;
  showStation(null);
  showTracking(null);
  $("otp").value = "";
  paintAccess();
}
async function selectSite(next, initialAuth) {
  if (!next || switching || authBusy || site === next) return;
  switching = true;
  venue.setVisible(false);
  ++epoch;
  ++authVersion;
  clearTimeout(refreshTimer);
  controller.abort();
  controller = new AbortController();
  revokeUI();
  setBusyNav();
  try {
    const auth = initialAuth || await read("/api/auth/status");
    const retained = new Set(auth.remembered_robot_ids || []);
    for (const id of new Set([...(auth.robot_ids || []), auth.pending_robot_id])) {
      if (id && id !== next.robot_id && !retained.has(id)) await post(authPath(id, "disconnect"));
    }
    site = next;
    missionFinished = null;
    renderSites();
    selectTab("control");
    notice("global-status");
    notice("access-status");
    $("site-title").textContent = siteLabel(site);
    $("mission-id").textContent = site.mission_id || "";
    $("scene-type").textContent = site.name + " · Planning scene preview";
    $("sim-position").textContent = "";
    $("robot-name").textContent = site.name;
    $("robot-kind").textContent = site.simulated ? "Simulation" : "Physical robot";
    void $("scene").setSite(site, controller.signal);
    ++trialRequest;
    $("trials-list").replaceChildren();
    notice("trials-status");
    draftId = null;
    approvalBusy = false;
    approvedStamp = undefined;
    approvedRevision = null;
    ++approvalVersion;
    $("approve-brief").hidden = true;
    $("approve-brief").disabled = false;
    $("approved-result").replaceChildren();
    $("approval-state").textContent = "Loading the mission record…";
    $("brief-form").reset();
    $("brief-result").replaceChildren();
    $("event-list").replaceChildren();
    $("build-brief").disabled = false;
    venue.setSite(site);
    notice("brief-status");
    granted = (auth.robot_ids || []).includes(site.robot_id);
    pending = auth.pending_robot_id === site.robot_id;
    const here = new URL(location.href);
    here.searchParams.set("site", site.robot_id);
    history.replaceState(null, "", here);
  } catch (e) {
    notice("global-status", "Could not release the previous robot. " + e.message, true);
  } finally {
    switching = false;
    venue.setVisible(!$("venue").hidden && !document.hidden);
    refreshing = false;
    paintAccess();
    if (site) void refresh();
  }
}
async function refresh() {
  if (!site || switching || refreshing) return;
  const token = epoch,
    v = authVersion,
    id = site.robot_id;
  refreshing = true;
  clearTimeout(refreshTimer);
  try {
    const approvalAtRequest = approvalVersion;
    const data = await read(endpoint(id, "overview"), { signal: controller.signal });
    if (!valid(token)) return;
    if (data.mission_finished) closeHandoff();
    else if (missionFinished === null) missionFinished = false;
    if (authVersion === v && !authBusy) {
      if (granted && !data.control) {
        revokeUI();
        notice("access-status", "Robot access ended. Verify to reconnect.");
      }
      if (data.control) {
        granted = true;
        pending = false;
      }
    }
    if (data.site && site.robot_id === "cerber" && (data.site.planning_map_name !== site.planning_map_name || data.site.planning_map_label !== site.planning_map_label)) {
      site.planning_map_name = data.site.planning_map_name;
      site.planning_map_label = data.site.planning_map_label;
      $("site-title").textContent = siteLabel(site);
      renderSites();
    }
    void $("scene").refreshPose(granted);
    showStation(site.simulated ? null : data.station_pose);
    showTracking(site.simulated ? null : data.native_tracking);
    $("mission-id").textContent = data.mission_id || site.mission_id || "";
    venue.setContext(data.location_context);
    if (approvalAtRequest === approvalVersion && !approvalBusy)
      showApproved(data.approved_handoff || null);
    renderEvents(data);
    paintAccess();
  } catch (e) {
    if (valid(token)) {
      showStation(null);
      showTracking(null);
      notice("global-status", "Overview unavailable. " + e.message, true);
    }
  } finally {
    if (valid(token)) {
      refreshing = false;
      refreshTimer = setTimeout(refresh, 3500);
    }
  }
}
async function accessAction(action, data) {
  if (!site || authBusy || switching) return;
  authBusy = true;
  ++authVersion;
  paintAccess();
  const id = site.robot_id;
  try {
    if (action === "disconnect") revokeUI();
    const result = await post(authPath(id, action), data);
    if (result.status === "code_sent") {
      pending = true;
      notice("access-status", "Enter the verification code for this robot.");
    }
    if (result.status === "connected") {
      granted = true;
      pending = false;
      $("otp").value = "";
      notice("access-status", "Access verified for " + site.name + ".");
    }
    if (result.status === "disconnected") notice("access-status", "Robot access released.");
  } catch (e) {
    notice("access-status", e.message, true);
    // A failed code may exhaust the challenge. Reconcile against this session.
    try {
      const state = await read("/api/auth/status");
      granted = (state.robot_ids || []).includes(id);
      pending = state.pending_robot_id === id;
    } catch {
      revokeUI();
    }
  } finally {
    authBusy = false;
    ++authVersion;
    paintAccess();
    if (action === "challenge" && pending) $("otp").focus();
  }
}
$("challenge").onclick = () => accessAction("challenge");
$("disconnect").onclick = () => accessAction("disconnect");
$("verify").onsubmit = (e) => {
  e.preventDefault();
  void accessAction("verify", { code: $("otp").value });
};
$("zoom-in").onclick = () => $("scene").scale(1.15);
$("zoom-out").onclick = () => $("scene").scale(1 / 1.15);
$("refresh").onclick = () => {
  void refresh();
  void loadTrials();
};
$("logout").onclick = async () => {
  if (switching) return;
  revokeUI();
  $("logout").disabled = true;
  try {
    await post("/api/auth/logout");
    location.replace("/login");
  } catch (e) {
    notice("global-status", e.message, true);
    $("logout").disabled = false;
  }
};
window.addEventListener("pagehide", () => {
  venue.setVisible(false);
  controller.abort();
});
function syncVenueVisibility() {
  venue.setVisible(!document.hidden && !$("venue").hidden && !switching);
}
window.addEventListener("pageshow", syncVenueVisibility);
document.addEventListener("visibilitychange", syncVenueVisibility);
const base64File = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(new Error("Could not read the image."));
    reader.readAsDataURL(file);
  });
function renderHandoff(container, result, references) {
  if (result.researched_at) {
    const at = new Date(result.researched_at);
    if (Number.isFinite(at.getTime()))
      container.append(element("small", "Venue researched " + at.toISOString().replace("T", " ").replace("Z", " UTC")));
  }
  container.append(element("p", result.summary));
  if (result.unknowns?.length) {
    const list = document.createElement("ul");
    for (const note of result.unknowns) list.append(element("li", note));
    container.append(element("h3", "Needs confirmation"), list);
  }
  const ids = result.source_ids || [];
  container.append(
    element(
      "small",
      [result.model, ids.length ? "Evidence: " + ids.join(", ") : ""].filter(Boolean).join(" · "),
    ),
  );
  const missionRefs = ids.filter(id => missionEvidenceLabels[id]);
  if (missionRefs.length)
    container.append(element("p", missionRefs.map(id => id + " · " + missionEvidenceLabels[id]).join(" / ")));
  for (const [id, observation] of Object.entries(result.observations || {}))
    if (ids.includes(id)) container.append(element("p", id + " · " + observation));
  for (const source of references || []) {
    if (!ids.includes(source.id)) continue;
    let url;
    try {
      url = new URL(source.url);
    } catch {
      continue;
    }
    if (!["https:", "http:"].includes(url.protocol)) continue;
    const a = element("a", source.id + " · " + source.title);
    a.href = url.href;
    a.rel = "noopener noreferrer";
    a.target = "_blank";
    const p = element("p", "");
    p.append(a);
    container.append(p);
  }
}
function showApproved(handoff) {
  const stamp = handoff ? (handoff.revision_id || handoff.approved_at) + "|" + (handoff.receipt?.recorded_at || "") : null;
  if (stamp === approvedStamp) return;
  approvedStamp = stamp;
  approvedRevision = handoff;
  $("readback-confirm").checked = false;
  paintAccess();
  if ($("handoff-history").open) void loadHandoffHistory();
  $("approved-result").replaceChildren();
  if (!handoff) {
    $("approval-state").textContent = "No handoff has been approved for this mission.";
    return;
  }
  const time = new Date(handoff.approved_at);
  $("approval-state").textContent = Number.isFinite(time.getTime())
    ? "Approved " + time.toISOString().replace("T", " ").replace("Z", " UTC")
    : "Approval time unavailable.";
  if (handoff.receipt) {
    $("approval-state").append(" · Receiving medic’s read-back recorded by operator ", activityTime(handoff.receipt.recorded_at));
  } else {
    $("approval-state").append(" · No receiving medic read-back recorded.");
  }
  // The signed-off evidence belongs to this snapshot, regardless of later venue searches.
  renderHandoff($("approved-result"), handoff, handoff.sources);
}
async function loadHandoffHistory(before = null) {
  if (!site || !granted || switching || !$("handoff-history").open) return;
  const sequence = ++historyVersion, robot = site.robot_id;
  const list = $("handoff-revisions");
  if (!before) list.replaceChildren();
  const older = $("older-handoffs");
  older.hidden = true;
  try {
    const page = await read(endpoint(robot, "brief/history") + (before ? "?before=" + encodeURIComponent(before) : ""), {signal: controller.signal});
    if (sequence !== historyVersion || !granted || !$("handoff-history").open) return;
    if (!page.revisions.length && !before) list.append(element("p", "No approved revisions yet."));
    for (const revision of page.revisions) {
      const detail = element("details", ""), label = element("summary", "Approved ");
      label.append(activityTime(revision.approved_at));
      detail.append(label);
      renderHandoff(detail, revision, revision.sources);
      const receipt = element("p", revision.receipt ? "Operator recorded read-back " : "No receiving medic read-back recorded.");
      if (revision.receipt) receipt.append(activityTime(revision.receipt.recorded_at));
      detail.append(receipt);
      if (revision.revision_id) detail.append(citedEvidence({
        robot, revision: revision.revision_id, mission: revision.mission_id, read, signal: controller.signal,
      }));
      list.append(detail);
    }
    historyCursor = page.next_before;
    older.hidden = !historyCursor;
  } catch (error) {
    if (sequence === historyVersion && granted) list.append(element("p", error.message));
  }
}
$("handoff-history").ontoggle = () => {
  if ($("handoff-history").open) void loadHandoffHistory();
  else ++historyVersion;
};
$("older-handoffs").onclick = () => void loadHandoffHistory(historyCursor);
$("readback-confirm").onchange = paintAccess;
$("record-readback").onclick = async () => {
  if (missionFinished !== false || !approvedRevision || approvedRevision.receipt || !granted || switching || readbackBusy || !$("readback-confirm").checked) return;
  const token = epoch, access = authVersion, revision = approvedRevision.revision_id;
  if (!revision) return;
  readbackBusy = true;
  ++approvalVersion;
  paintAccess();
  try {
    const result = await post(endpoint(site.robot_id, "brief/acknowledge"), {revision_id: revision, confirmed: true}, controller.signal);
    if (valid(token) && access === authVersion && approvedRevision?.revision_id === revision) showApproved(result);
  } catch (error) {
    if (valid(token) && access === authVersion) notice("brief-status", error.message, true);
  } finally {
    if (valid(token) && access === authVersion) {
      ++approvalVersion;
      readbackBusy = false;
      paintAccess();
    }
  }
};
$("brief-form").onsubmit = async (e) => {
  e.preventDefault();
  if (
    !site ||
    missionFinished !== false ||
    switching ||
    approvalBusy ||
    $("build-brief").disabled ||
    !$("brief-consent").checked
  )
    return;
  const token = epoch,
    id = site.robot_id;
  draftId = null;
  $("approve-brief").hidden = true;
  $("build-brief").disabled = true;
  $("brief-result").replaceChildren();
  const accessVersion = authVersion;
  notice("brief-status", "Researching the selected location with Tavily and collecting mission evidence for Gemini…");
  try {
    const selected = camera.selectedFrame();
    const file = selected?.blob || $("frame").files[0];
    if (file && (file.type !== "image/jpeg" || file.size > 1000000))
      throw new Error("Choose a JPEG up to 1 MB.");
    const location = venue.lookupCoordinates();
    if (!location) throw new Error("Choose a current location in Venue research, then generate the handoff again.");
    const data = { drill_consent: true };
    if (Object.keys(location).length) data.location = location;
    if ($("observation").value.trim()) data.observation = $("observation").value.trim();
    if (file) data.image_base64 = await base64File(file);
    if (!valid(token) || missionFinished || !$("brief-consent").checked || (selected && selected !== camera.selectedFrame())) return;
    const result = await post(endpoint(id, "brief"), data, controller.signal);
    if (!valid(token) || missionFinished || (result.robot_scoped && (!granted || accessVersion !== authVersion))) return;
    $("brief-result").append(element("h3", "Draft handoff"));
    renderHandoff($("brief-result"), result, result.sources);
    draftId = result.draft_id || null;
    $("approve-brief").hidden = !draftId;
    notice("brief-status", "Handoff ready for human review.");
  } catch (err) {
    if (valid(token) && !missionFinished) {
      notice("brief-status", err.message, true);
      if (err.status === 409) void refresh();
    }
  } finally {
    if (valid(token)) $("build-brief").disabled = false;
  }
};
$("approve-brief").onclick = async () => {
  if (!site || missionFinished || switching || !draftId || approvalBusy || $("build-brief").disabled) return;
  const token = epoch,
    id = site.robot_id,
    reviewed = draftId;
  approvalBusy = true;
  ++approvalVersion;
  $("approve-brief").disabled = true;
  $("build-brief").disabled = true;
  notice("brief-status", "Submitting your approval…");
  try {
    const response = await post(
      endpoint(id, "brief/approve"),
      { draft_id: reviewed },
      controller.signal,
    );
    if (!valid(token) || draftId !== reviewed) return;
    const handoff =
      response.approved_handoff || (response.approved_at && response.summary ? response : null);
    if (handoff) showApproved(handoff);
    draftId = null;
    $("approve-brief").hidden = true;
    $("brief-result").replaceChildren();
    notice("brief-status", "Your approval was recorded for this mission.");
  } catch (error) {
    if (!valid(token) || missionFinished) return;
    if ([403, 404, 409, 410].includes(error.status)) {
      draftId = null;
      $("approve-brief").hidden = true;
      notice("brief-status", error.message, true);
    } else notice("brief-status", error.message, true);
  } finally {
    if (valid(token)) {
      ++approvalVersion;
      approvalBusy = false;
      $("approve-brief").disabled = false;
      $("build-brief").disabled = false;
      void refresh();
    }
  }
};
async function loadTrials() {
  if (switching || !site) return;
  const token = epoch,
    requestId = ++trialRequest;
  notice("trials-status", "Loading mission trials…");
  try {
    const data = await read(endpoint(site.robot_id, "trials"), { signal: controller.signal });
    if (!valid(token) || requestId !== trialRequest) return;
    $("trials-list").replaceChildren();
    const trials = data.trials || [];
    let message = trials.length ? "" : "No recorded trials for this robot.";
    if (data.archive_status === "retrying") message = "Showing local history while the gateway retries ClickHouse.";
    if (data.archive_status === "query unavailable") message = "Showing local history. The last ClickHouse query was unavailable.";
    notice("trials-status", message);
    if (!trials.length) return;
    const table = document.createElement("table");
    const header = table.createTHead().insertRow();
    const counts = [
      ...(site.simulated ? [
        ["Map goals", "map_goals"],
        ["Map arrivals", "map_arrivals"],
        ["Map stops", "map_stops"],
        ["Rejected goals", "map_rejections"],
      ] : []),
      ["Joystick commands", "joystick_requests"],
      ["Drive stops", "stops"],
      ["Clips", "clips"],
      ["Rejected drive commands", "rejections"],
      ["Drive timeouts", "drive_timeouts"],
    ];
    for (const title of [
      "Mission",
      "Started (UTC)",
      "Drill finished (UTC)",
      "Start to finish",
      "Gateway session",
      "Events",
      ...counts.map(([label]) => label),
      "Source",
    ]) {
      const th = element("th", title);
      th.scope = "col";
      header.append(th);
    }
    const body = table.createTBody();
    for (const trial of trials) {
      const tr = body.insertRow();
      const name = String(trial.mission_id || "").slice(0, 8) + (trial.current ? " · current" : "");
      tr.insertCell().textContent = name;
      tr.insertCell().append(activityTime(trial.started_at));
      tr.insertCell().append(activityTime(trial.drill_finished_at));
      for (const value of [
        intervalText(trial.drill_elapsed_ms) || "—",
        trial.status,
        trial.event_count,
        ...counts.map(([, field]) => trial[field]),
        trial.source,
      ])
        tr.insertCell().textContent = String(value ?? "—");
    }
    $("trials-list").append(table);
  } catch (e) {
    if (valid(token) && requestId === trialRequest) notice("trials-status", e.message, true);
  }
}
try {
  const [data, auth] = await Promise.all([read("/api/fleet"), read("/api/auth/status")]);
  for (const s of data.sites) sites.set(s.robot_id, s);
  $("site-count").textContent = String(sites.size);
  $("user").textContent = auth.username || "Medic session";
  if (!sites.size) notice("global-status", "No fleet locations are configured.");
  else {
    const requested = sites.get(new URLSearchParams(location.search).get("site"));
    await selectSite(
      requested || sites.get(auth.robot_id || auth.pending_robot_id) || data.sites[0],
      auth,
    );
  }
} catch (e) {
  notice("global-status", e.message, true);
}
