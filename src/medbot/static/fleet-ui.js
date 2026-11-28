import {
  startRecording,
  ambiguousCommand,
  proposeVoiceAction,
  confirmVoiceAction,
  patientIntro,
} from "./fleet-voice.js";
import { on } from "./panel/state.js";
import { mountPatientDrill } from "./fleet-drill.js";

const $ = (id) => document.getElementById(id);
const sites = new Map();
let site,
  epoch = 0,
  authVersion = 0,
  switching = false,
  authBusy = false;
let granted = false,
  pending = false,
  research = null,
  controller = new AbortController();
let refreshing = false,
  refreshTimer,
  moving,
  socket,
  socketReady = false;
let recorder,
  voiceVersion = 0,
  voiceBusy = false,
  player,
  soundUrl,
  finishPlayback,
  encounterSpeechVersion,
  interpretation = 0,
  proposal;
let draftId = null,
  approvedStamp,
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
async function request(path, options = {}) {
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
  return response;
}
const read = async (path, options) => (await request(path, options)).json();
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
const drill = mountPatientDrill({ read, post, openAccess() {
  selectTab("control");
  (pending ? $("otp") : $("challenge")).focus();
} });
on("exercise-person", (personId) => {
  if (!granted || !site?.map_control) return;
  selectTab("encounter");
  drill.selectPerson(personId);
});
on("simulation-goal-rejected", ({robotId, reason}) => drill.rejected(robotId, reason));
function selectTab(id) {
  drill.setVisible(id === "encounter");
  for (const b of $("tabs").querySelectorAll("button")) {
    const selected = b.getAttribute("aria-controls") === id;
    b.setAttribute("aria-selected", String(selected));
    b.tabIndex = selected ? 0 : -1;
    $(b.getAttribute("aria-controls")).hidden = !selected;
  }
  if (moving) halt();
  if (id !== "voice") clearProposal();
  if (id === "events" && site) void loadTrials();
  if (id === "venue" && site) void loadVenue(false);
  if (id === "brief" && site) void refresh();
  if (id !== "voice" && (recorder || player || voiceBusy)) clearVoice(true);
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
  $("granted").hidden = !granted;
  $("console-link").hidden = Boolean(site?.simulated);
  $("sim-connect").hidden = !site?.simulated || site?.map_control || socketReady;
  $("map-stop").hidden = !site?.map_control;
  $("scene").setWalking(granted && !switching && site?.map_control ? site.robot_id : null);
  drill.setSite(granted && !switching && site?.map_control ? site.robot_id : null);
  $("sim-connect").disabled = Boolean(socket) || busy;
  $("sim-panel").hidden = !(site?.simulated && socketReady && granted);
  $("voice-inputs").disabled = busy;
  $("voice-access").hidden = granted;
  $("control-intro").textContent = granted
    ? site?.simulated
      ? "Click a reachable destination on the floor model to walk the simulated robot."
      : "Open the native console for the physical robot’s camera and drive controls."
    : "Verify this robot to use its controls.";
  setBusyNav();
  updateVoice();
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
    const location = element("span", s.location);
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
  research = data || null;
  $("sources").replaceChildren();
  const retrieved = Date.parse(data?.retrieved_at);
  const details = [];
  if (data?.calendar_date) details.push("Berlin calendar date " + data.calendar_date);
  if (Number.isFinite(retrieved)) {
    details.push("Retrieved " + new Date(retrieved).toLocaleString(undefined, {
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
    section.append(element("h3", "Organizer schedule for " + schedule.date));
    section.append(element("p", schedule.scope));
    if (schedule.status === "matched") {
      for (const excerpt of schedule.excerpts) section.append(element("p", excerpt));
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
  if (Number.isFinite(ev.duration_ms))
    fields.push(
      (["position_observed", "position_estimated"].includes(ev.kind) ? "Sample age " : "") +
        Math.round(ev.duration_ms) +
        " ms",
    );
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
    const time = element("time", String(ev.captured_at).slice(11, 19) + " UTC");
    const desc = String(ev.kind).replaceAll("_", " ");
    const body = element("span", desc);
    const details = telemetryDetail(ev);
    if (details) body.append(element("small", details));
    li.append(time, body);
    $("event-list").append(li);
  }
}
function halt() {
  if (moving) {
    clearInterval(moving.timer);
    moving.button.classList.remove("held");
    moving = null;
  }
  if (socket?.readyState === WebSocket.OPEN) socket.send('{"t":"stop"}');
}
function closeSim() {
  halt();
  const old = socket;
  socket = undefined;
  socketReady = false;
  if (old) old.close();
}
function stopPlayback() {
  const finish = finishPlayback;
  finishPlayback = null;
  if (player) {
    player.onended = null;
    player.pause();
    player = null;
  }
  if (soundUrl) {
    URL.revokeObjectURL(soundUrl);
    soundUrl = null;
  }
  finish?.();
}
function clearVoice(keepConsent = false) {
  voiceVersion++;
  voiceBusy = false;
  clearProposal();
  if (recorder) {
    recorder.stop().catch(() => {});
    recorder = null;
  }
  stopPlayback();
  $("capture").textContent = "Record command";
  if (!keepConsent) $("voice-consent").checked = false;
  $("readback").value = "";
  notice("voice-status");
  updateVoice();
}
function updateVoice() {
  const enabled = (granted || $("role").value === "Medic") && $("voice-consent").checked;
  $("capture").disabled = !enabled || (voiceBusy && !recorder);
  $("speak").disabled = !granted || !enabled || voiceBusy || !$("readback").value.trim();
  $("preview-intent").disabled = !enabled || voiceBusy || !$("readback").value.trim();
  $("patient-prompt").disabled = !enabled || voiceBusy;
  $("patient-prompt").hidden = $("role").value !== "Patient actor";
  $("role-help").textContent = roleHints[$("role").value];
  if (proposal)
    $("apply-intent").disabled = voiceBusy || !confirmVoiceAction(proposal, drillContext());
}
function revokeUI() {
  granted = pending = false;
  closeSim();
  clearVoice();
  showStation(null);
  showTracking(null);
  $("otp").value = "";
  paintAccess();
}
async function selectSite(next, initialAuth) {
  if (!next || switching || authBusy || site === next) return;
  switching = true;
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
    renderSites();
    selectTab("control");
    notice("global-status");
    notice("access-status");
    $("role").selectedIndex = 0;
    $("planning-link").href = "/panel?site=" + encodeURIComponent(site.robot_id);
    $("site-title").textContent = site.location;
    $("mission-id").textContent = site.mission_id || "";
    $("scene-type").textContent = site.city + " · Demo coordinates";
    $("sim-position").textContent = "";
    $("robot-name").textContent = site.name;
    $("robot-kind").textContent = site.simulated ? "Simulation" : "Physical robot";
    $("coordinates").textContent =
      site.latitude.toFixed(4) + "° N  /  " + site.longitude.toFixed(4) + "° E";
    for (const el of document.querySelectorAll(".where")) el.textContent = site.location;
    void $("scene").setSite(site, controller.signal);
    ++trialRequest;
    $("trials-list").replaceChildren();
    notice("trials-status");
    draftId = null;
    approvalBusy = false;
    approvedStamp = undefined;
    ++approvalVersion;
    $("approve-brief").hidden = true;
    $("approve-brief").disabled = false;
    $("approved-result").replaceChildren();
    $("approval-state").textContent = "Loading the mission record…";
    $("brief-form").reset();
    $("brief-result").replaceChildren();
    $("event-list").replaceChildren();
    $("build-brief").disabled = false;
    $("lookup").disabled = false;
    renderSources(null);
    notice("research-status");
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
    if (site.simulated && !site.map_control && data.pose) {
      const [x, y] = data.pose;
      $("sim-position").textContent = "Simulator position · x " + x.toFixed(1) + " m · y " + y.toFixed(1) + " m";
    }
    showStation(site.simulated ? null : data.station_pose);
    showTracking(site.simulated ? null : data.native_tracking);
    $("mission-id").textContent = data.mission_id || site.mission_id || "";
    if (
      data.research &&
      research?.retrieved_at !== data.research.retrieved_at &&
      !$("lookup").disabled
    )
      renderSources(data.research);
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
      refreshTimer = setTimeout(refresh, moving ? 350 : 3500);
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
$("voice-access").onclick = () => {
  selectTab("control");
  (pending ? $("otp") : $("challenge")).focus();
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
$("sim-connect").onclick = () => {
  if (!site?.simulated || !granted || switching || socket) return;
  const token = epoch;
  const url = new URL("/ws/fleet/" + encodeURIComponent(site.robot_id) + "/drive", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = (socket = new WebSocket(url));
  paintAccess();
  ws.onmessage = (e) => {
    if (socket !== ws || !valid(token)) return;
    let msg;
    try {
      msg = JSON.parse(e.data);
    } catch {
      ws.close();
      return;
    }
    if (msg.t === "hello") {
      socketReady = true;
      paintAccess();
      notice("access-status", "Simulator connected.");
    } else if (msg.t === "rejected" || msg.t === "link") {
      halt();
      notice("access-status", "Simulation command rejected.", true);
    }
  };
  ws.onclose = (e) => {
    if (socket !== ws || !valid(token)) return;
    socket = null;
    socketReady = false;
    halt();
    paintAccess();
    notice(
      "access-status",
      e.code === 4409 ? "Another operator holds the simulator." : "Simulator disconnected.",
    );
    void refresh();
  };
};
function startMotion(button, pointerId) {
  if (
    !site?.simulated ||
    !granted ||
    !socketReady ||
    socket?.readyState !== WebSocket.OPEN ||
    moving
  )
    return;
  if (pointerId !== undefined) button.setPointerCapture(pointerId);
  const [vx, vy, yaw] = button.dataset.drive.split(",").map(Number);
  const send = () => {
    if (socket?.readyState === WebSocket.OPEN)
      socket.send(JSON.stringify({ t: "cmd", vx, vy, yaw }));
  };
  moving = { button, timer: setInterval(send, 90) };
  button.classList.add("held");
  send();
  void refresh();
}
for (const b of $("pad").querySelectorAll("[data-drive]")) {
  b.onpointerdown = (e) => {
    if (e.isPrimary && e.button === 0) {
      e.preventDefault();
      startMotion(b, e.pointerId);
    }
  };
  b.onpointerup =
    b.onpointercancel =
    b.onlostpointercapture =
      () => {
        if (moving?.button === b) halt();
      };
  b.onkeydown = (e) => {
    if (["Enter", " "].includes(e.key)) {
      e.preventDefault();
      if (!e.repeat) startMotion(b);
    }
  };
  b.onkeyup = (e) => {
    if (["Enter", " "].includes(e.key)) {
      e.preventDefault();
      halt();
    }
  };
  b.onblur = () => {
    if (moving?.button === b) halt();
  };
}
$("sim-stop").onclick = halt;
$("map-stop").onclick = () => $("scene").walk?.stop();
window.addEventListener("blur", () => {
  if (moving) halt();
});
window.addEventListener("pagehide", () => {
  $("scene").setWalking(null);
  controller.abort();
  closeSim();
  clearVoice();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    if (moving) halt();
    clearVoice();
  }
});
const freshVenue = (data) => {
  const age = Date.now() - Date.parse(data?.retrieved_at);
  return age >= 0 && age < 15 * 60 * 1000;
};
async function loadVenue(force) {
  if (!site || switching || $("lookup").disabled || (!force && freshVenue(research))) return;
  const token = epoch;
  $("lookup").disabled = true;
  notice("research-status", "Checking official maps, organizer calendars and recent notices…");
  try {
    // Another tab may have completed a lookup while this page was closed.
    if (!force && !research) {
      const overview = await read(endpoint(site.robot_id, "overview"), {signal:controller.signal});
      if (!valid(token)) return;
      if (freshVenue(overview.research)) {
        renderSources(overview.research);
        notice("research-status");
        return;
      }
    }
    const result = await post(endpoint(site.robot_id, "research"), undefined, controller.signal);
    if (!valid(token)) return;
    renderSources(result);
    notice("research-status", result.sources.length
      ? result.sources.length + " public references returned."
      : "No matching public references were found.");
  } catch (e) {
    if (valid(token)) notice("research-status", e.message, true);
  } finally {
    if (valid(token)) $("lookup").disabled = false;
  }
}
$("lookup").onclick = () => void loadVenue(true);
const base64File = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(new Error("Could not read the image."));
    reader.readAsDataURL(file);
  });
function renderHandoff(container, result, references) {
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
  const stamp = handoff ? (handoff.draft_id || "") + "|" + handoff.approved_at : null;
  if (stamp === approvedStamp) return;
  approvedStamp = stamp;
  $("approved-result").replaceChildren();
  if (!handoff) {
    $("approval-state").textContent = "No handoff has been approved for this mission.";
    return;
  }
  const time = new Date(handoff.approved_at);
  $("approval-state").textContent = Number.isFinite(time.getTime())
    ? "Approved " + time.toISOString().replace("T", " ").replace("Z", " UTC")
    : "Approval time unavailable.";
  // The signed-off evidence belongs to this snapshot, regardless of later venue searches.
  renderHandoff($("approved-result"), handoff, handoff.sources);
}
$("brief-form").onsubmit = async (e) => {
  e.preventDefault();
  if (
    !site ||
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
  notice("brief-status", "Preparing a logistics handoff…");
  try {
    const file = $("frame").files[0];
    if (file && (file.type !== "image/jpeg" || file.size > 1000000))
      throw new Error("Choose a JPEG up to 1 MB.");
    const data = { drill_consent: true };
    if ($("observation").value.trim()) data.observation = $("observation").value.trim();
    if (file) data.image_base64 = await base64File(file);
    if (!valid(token)) return;
    const result = await post(endpoint(id, "brief"), data, controller.signal);
    if (!valid(token)) return;
    $("brief-result").append(element("h3", "Draft handoff"));
    renderHandoff($("brief-result"), result, result.sources ?? research?.sources);
    draftId = result.draft_id || null;
    $("approve-brief").hidden = !draftId;
    notice("brief-status", "Handoff ready for human review.");
  } catch (err) {
    if (valid(token)) notice("brief-status", err.message, true);
  } finally {
    if (valid(token)) $("build-brief").disabled = false;
  }
};
$("approve-brief").onclick = async () => {
  if (!site || switching || !draftId || approvalBusy || $("build-brief").disabled) return;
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
    if (!valid(token)) return;
    if ([403, 404, 409, 410].includes(error.status)) {
      draftId = null;
      $("approve-brief").hidden = true;
      notice("brief-status", error.message + " Generate a new draft to review.", true);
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
const roleHints = {
  Volunteer:
    "Try “move the robot to the right”, “approach the nearest person” or “ask if they need help”. Verify a simulated robot first.",
  "Patient actor": "Listen to the exercise audio prompt, then reply “yes” or “repeat”.",
  Medic:
    "Try “show me mission activity”, “switch to Cerber two” or “how are you feeling?”. Verify a simulated robot for movement and patient questions.",
};
const voiceExamples = {
  Volunteer: "Move the robot to the right",
  "Patient actor": "I can hear you.",
  Medic: "Open the handoff brief",
};
function clearProposal() {
  interpretation++;
  proposal = null;
  $("candidate").hidden = true;
}
function drillContext() {
  const connection = site?.map_control
    ? $("scene").walk?.connection
    : socketReady && socket?.readyState === WebSocket.OPEN && socket;
  return {
    granted: granted && !switching && !authBusy,
    consented: $("voice-consent").checked,
    epoch,
    role: $("role").value,
    words: $("readback").value,
    id: site?.robot_id,
    sites: [...sites.values()],
    simulated: site?.simulated,
    driveReady: Boolean(connection),
    mapControl: Boolean(site?.map_control),
    connection,
  };
}
async function previewIntent(navigate = false) {
  clearProposal();
  const context = drillContext();
  if (!site || !context.consented || switching || !context.words.trim()) return;
  const version = interpretation;
  let proposed = proposeVoiceAction(context);
  if (!proposed && context.role !== "Patient actor" && !ambiguousCommand(context.words)) {
    notice("voice-status", "Gemini is interpreting your request…");
    try {
      const answer = await post(
        endpoint(context.id, "voice/intent"),
        {
          role: context.role,
          text: context.words,
          drill_consent: true,
        },
        controller.signal,
      );
      if (version !== interpretation || !valid(context.epoch)) return;
      proposed = proposeVoiceAction(context, answer.intent);
    } catch (error) {
      if (version === interpretation && valid(context.epoch))
        notice("voice-status", error.message + " " + roleHints[context.role], true);
      return;
    }
  }
  if (version !== interpretation || !valid(context.epoch)) return;
  if (!proposed || !confirmVoiceAction(proposed, drillContext())) {
    notice("voice-status", "Please give one available request. " + roleHints[context.role]);
    return;
  }
  proposal = proposed;
  $("candidate-description").textContent = proposal.label;
  $("candidate").hidden = false;
  notice("voice-status", "Ready for review.");
  updateVoice();
  if (navigate && ["tab", "review"].includes(proposal.type)) await applyIntent();
}
$("preview-intent").onclick = () => void previewIntent();
on("online", updateVoice);
async function applyIntent() {
  const item = confirmVoiceAction(proposal, drillContext());
  clearProposal();
  if (!item) return;
  if (item.type === "tab" || item.type === "review") {
    const tab = item.tab || "encounter";
    selectTab(tab);
    $("tab-" + tab).focus();
    if (item.type === "review") $("after-action")?.scrollIntoView({ block: "center" });
    return;
  }
  if (item.type === "site") {
    await selectSite(sites.get(item.target));
    return;
  }
  if (item.type === "planning") {
    $("planning-link").click();
    return;
  }
  if (item.type === "search") {
    selectTab("venue");
    $("lookup").click();
    return;
  }
  if (item.type === "reply") {
    void playSpeech(item.reply);
    return;
  }
  if (["question", "approach", "interview"].includes(item.type)) {
    const fresh = () =>
      valid(item.epoch) &&
      granted &&
      site?.simulated &&
      $("voice-consent").checked &&
      (!item.connection || $("scene").walk?.connection === item.connection);
    try {
      const roster = await read(endpoint(item.id, "encounters"), { signal: controller.signal });
      if (!fresh()) return;
      const people = (roster.people || [])
        .filter((p) => Number.isFinite(p.distance_m))
        .sort((a, b) => a.distance_m - b.distance_m);
      const selected = $("drill-person")?.value;
      const person =
        item.type === "question"
          ? people.find((p) => p.nearby && p.id === selected) || people.find((p) => p.nearby)
          : people[0];
      if (!person) {
        notice("voice-status", "No staged person is within reach for this request.", true);
        return;
      }
      if (item.type === "approach") {
        const sent = $("scene").walk?.goto(person.approach.x, person.approach.y);
        notice(
          "voice-status",
          sent
            ? "Walking to " + person.name + " in the simulation."
            : "Map simulation disconnected.",
          !sent,
        );
        return;
      }
      if (item.type === "interview") {
        selectTab("encounter");
        drill.selectPerson(person.id);
        if ($("drill-person").value === person.id && !$("drill-start").disabled) {
          $("drill-start").click();
        }
        return;
      }
      const { turn, person: updated } = await post(
        endpoint(item.id, "encounters/" + encodeURIComponent(person.id) + "/ask"),
        { topic: item.topic },
        controller.signal,
      );
      if (!fresh()) return;
      selectTab("encounter");
      document.dispatchEvent(
        new CustomEvent("medbot:encounter-turn", {
          detail: { robotId: item.id, person: updated, turn },
        }),
      );
      document.dispatchEvent(
        new CustomEvent("medbot:speak-encounter", {
          detail: { robotId: item.id, turn, consented: true },
        }),
      );
    } catch (error) {
      if (valid(item.epoch)) notice("voice-status", error.message, true);
    }
    return;
  }
  const [vx, vy] = item.vector;
  if (item.mapControl) {
    const walk = $("scene").walk;
    const sent = vx || vy ? walk.step(vx, vy) : walk.stop();
    notice(
      "voice-status",
      sent ? "Confirmed map simulation command sent." : "Map simulation disconnected.",
      !sent,
    );
    return;
  }
  if (!site.simulated || !socketReady || socket?.readyState !== WebSocket.OPEN) return;
  halt();
  if (vx || vy) {
    socket.send(JSON.stringify({ t: "cmd", vx, vy, yaw: 0 }));
    moving = { timer: setTimeout(halt, 200), button: $("apply-intent") };
  }
  notice("voice-status", "Confirmed simulator action sent.");
}
$("apply-intent").onclick = () => {
  if (!voiceBusy) void applyIntent();
};
$("patient-prompt").onclick = () => {
  if ($("role").value === "Patient actor") void playSpeech(patientIntro);
};
$("role").onchange = () => {
  clearVoice();
  $("readback").placeholder = voiceExamples[$("role").value];
};
$("voice-consent").onchange = () => {
  if (!$("voice-consent").checked) clearVoice();
  updateVoice();
};
$("readback").oninput = () => {
  clearProposal();
  updateVoice();
};
const voiceValid = (v, t) =>
  valid(t) &&
  v === voiceVersion &&
  (granted || $("role").value === "Medic") &&
  $("voice-consent").checked;
$("capture").onclick = async () => {
  if (recorder) {
    $("capture").disabled = true;
    recorder.stop().catch(() => {});
    return;
  }
  if (voiceBusy || (!granted && $("role").value !== "Medic") || !$("voice-consent").checked) return;
  clearProposal();
  stopPlayback();
  const v = ++voiceVersion,
    t = epoch,
    id = site.robot_id;
  voiceBusy = true;
  updateVoice();
  notice("voice-status", "Requesting microphone access…");
  try {
    const take = await startRecording();
    if (!voiceValid(v, t)) {
      await take.stop();
      return;
    }
    recorder = take;
    updateVoice();
    $("capture").textContent = "Stop and transcribe";
    notice("voice-status", "Recording this exercise turn. Stops after 12 seconds.");
    const pcm = await take.finished;
    if (!voiceValid(v, t)) return;
    recorder = null;
    updateVoice();
    notice("voice-status", "Transcribing your exercise turn…");
    const transcribe =
      $("role").value === "Medic" ? "voice/workspace-transcribe" : "voice/transcribe";
    const result = await read(endpoint(id, transcribe) + "?drill_consent=true", {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: pcm,
      signal: controller.signal,
    });
    if (!voiceValid(v, t)) return;
    $("readback").value = result.text.slice(0, 350);
    notice(
      "voice-status",
      result.text.length > 350
        ? "Transcript received. First 350 characters copied for read-back."
        : "Transcript ready. Review the read-back or proposed action.",
    );
    await previewIntent(true);
  } catch (e) {
    if (voiceValid(v, t)) notice("voice-status", e.message, true);
  } finally {
    if (v === voiceVersion) {
      recorder = null;
      voiceBusy = false;
      $("capture").textContent = "Record command";
      updateVoice();
    }
  }
};
async function playLine(robotId, text, current) {
  const response = await request(endpoint(robotId, "voice/speak") + "?drill_consent=true", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
    signal: controller.signal,
  });
  const audio = await response.blob();
  if (!current()) return false;
  soundUrl = URL.createObjectURL(audio);
  player = new Audio(soundUrl);
  const line = player;
  const finished = new Promise((resolve) => {
    finishPlayback = resolve;
  });
  let failed = false;
  line.onended = stopPlayback;
  line.onerror = () => {
    if (line === player) {
      failed = true;
      stopPlayback();
    }
  };
  try {
    await line.play();
    await finished;
    if (failed) throw new Error("The browser could not play the exercise audio.");
    return current();
  } finally {
    if (player === line) stopPlayback();
  }
}

async function playSpeech(text) {
  if (voiceBusy || !granted || !$("voice-consent").checked) return;
  const t = epoch,
    v = ++voiceVersion;
  stopPlayback();
  voiceBusy = true;
  updateVoice();
  notice("voice-status", "Generating the exercise read-back…");
  try {
    if (await playLine(site.robot_id, text, () => granted && voiceValid(v, t)))
      notice("voice-status", "Read-back complete.");
  } catch (e) {
    if (voiceValid(v, t)) notice("voice-status", e.message, true);
  } finally {
    if (v === voiceVersion) {
      voiceBusy = false;
      updateVoice();
    }
  }
}
$("speak").onclick = () => void playSpeech($("readback").value.trim());

document.addEventListener("medbot:cancel-encounter-speech", () => {
  if (encounterSpeechVersion !== voiceVersion) return;
  voiceVersion++;
  stopPlayback();
  voiceBusy = false;
  updateVoice();
});

document.addEventListener("medbot:speak-encounter", async ({ detail }) => {
  const { robotId, turn, consented, done } = detail || {};
  if (
    !consented ||
    !turn ||
    site?.robot_id !== robotId ||
    !site.simulated ||
    !granted ||
    switching
  ) {
    done?.(false);
    return;
  }
  if (recorder) {
    done?.(false);
    return;
  }
  const t = epoch,
    v = ++voiceVersion;
  encounterSpeechVersion = v;
  const current = () => valid(t) && granted && v === voiceVersion && site?.robot_id === robotId;
  stopPlayback();
  voiceBusy = true;
  updateVoice();
  let complete = false;
  try {
    for (const line of [turn.question, turn.answer]) {
      if (!line || !current() || !(await playLine(robotId, line, current))) return;
    }
    complete = true;
  } catch (error) {
    if (current())
      notice(
        "global-status",
        "Gradium audio unavailable. The exercise dialogue is visible in Patient drill. " +
          error.message,
        true,
      );
  } finally {
    if (v === voiceVersion) {
      encounterSpeechVersion = null;
      voiceBusy = false;
      updateVoice();
    }
    done?.(complete);
  }
});

const quickVoice = $("quick-voice");
function openMicrophone() {
  if (!site || switching || authBusy) return;
  selectTab("voice");
  if (!$("voice-consent").checked) {
    $("voice-consent").focus();
    notice("voice-status", "Confirm sharing exercise audio to start recording.");
  } else if (!$("capture").disabled) {
    $("capture").click();
  } else {
    $("readback").focus();
  }
}
quickVoice.onclick = openMicrophone;
document.addEventListener("keydown", (event) => {
  if (event.altKey && event.code === "KeyV" && !event.repeat) {
    event.preventDefault();
    openMicrophone();
  }
});
$("readback").onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    if (!$("preview-intent").disabled) void previewIntent();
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
    notice("trials-status", trials.length ? "" : "No recorded trials for this robot.");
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
      "Status",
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
      const start = String(trial.started_at || "")
        .replace("T", " ")
        .slice(0, 19);
      const name = String(trial.mission_id || "").slice(0, 8) + (trial.current ? " · current" : "");
      for (const value of [
        name,
        start,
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
