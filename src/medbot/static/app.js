// The drive page. One WebSocket to /ws/drive. While a button or key is held it
// sends stick values (-1..1) ten times a second. The server stops the robot
// when they stop coming (the dead-man), when this socket closes, and at once
// when the last key is let go.

const $ = (sel) => document.querySelector(sel);
const MOVES = {
  forward: [1, 0, 0], back: [-1, 0, 0],
  left: [0, 1, 0], right: [0, -1, 0],
  "turn-left": [0, 0, 1], "turn-right": [0, 0, -1],
};
const KEYS = { KeyW: "forward", KeyS: "back", KeyQ: "left", KeyE: "right", KeyA: "turn-left", KeyD: "turn-right" };

let ws = null;
let fullStick = null;
const held = new Set();
// With the watchdog (--relay): what it does after a lost link. null without it, or while it is not heard.
//   "drive"  it passes our commands on        "back"   it walks the robot back
//   "wait"   it asks the person what now      "probe"  it looks for connection
let recovery = null;
const free = () => recovery === null || recovery === "drive"; // the pad drives the robot
// How long "look for connection" walks. Short: in simulation a robot that turns a little
// by itself does not find its way back after 5 s (scripts/walk-back-sweep.py).
const LOOK_S = 3;

function say(text, bad) {
  $("#said").textContent = text;
  $("#said").className = "said" + (bad ? " error" : "");
}
function pill(el, text, kind) { el.textContent = text; el.className = "pill " + (kind || ""); }

// --- the drive socket ----------------------------------------------------------

function connect() {
  // wss when the page itself came over TLS; today medbot serves http on 127.0.0.1 only (docs/security.md).
  const mine = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/drive`);
  ws = mine;
  mine.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.t === "hello") { fullStick = m.full_stick; drawSpeed(); pill($("#session"), "this tab drives", "ok"); draw(); }
    else if (m.t === "link") say(`Command not sent: ${m.error || "no route to the robot"}`, true);
    else if (m.t === "rejected") say(`The server refused a message: ${m.reason}`, true);
  };
  mine.onclose = (e) => {
    if (ws !== mine) return;
    ws = null;
    window.dispatchEvent(new Event("medbot:grant-revoked"));
    clearHeld();
    pill($("#session"), e.code === 4409 ? "another tab drives" : e.code === 4403 ? "robot access ended" : "not connected", "bad");
    draw();
    if (e.code === 4403 && location.pathname === "/console") {
      // medbot --fleet (PR #38): the verification of Cerber 01 ended or was released. The server stopped the robot
      // if it moved. No reconnect: it is refused until the medic verifies the robot again.
      fullStick = null;
      accessEnded();
      return;
    }
    setTimeout(connect, 2000);
  };
}

const send = (m) => ws && ws.readyState === WebSocket.OPEN && ws.send(JSON.stringify(m));
const driving = () => ws && ws.readyState === WebSocket.OPEN && fullStick;

let idle = 0;
setInterval(() => {
  if (!driving()) return;
  if (held.size === 0) { if (++idle >= 10) { idle = 0; send({ t: "ping" }); } return; }
  idle = 0;
  const part = Number($("#speed").value) / 100;
  let [vx, vy, yaw] = [0, 0, 0];
  for (const m of held) { const [x, y, w] = MOVES[m]; vx += x; vy += y; yaw += w; }
  const clip = (v) => Math.max(-1, Math.min(1, v)) * part;
  send({ t: "cmd", vx: clip(vx), vy: clip(vy), yaw: clip(yaw) });
}, 100);

// --- holding and letting go --------------------------------------------------------

function mark() {
  for (const b of document.querySelectorAll("#pad [data-move]")) b.classList.toggle("held", held.has(b.dataset.move));
  $("#posture").disabled = held.size > 0 || !free(); // the watchdog passes no stand/sit on while it walks the robot or waits
}
function hold(move) { if (!driving() || !free() || held.has(move)) return; held.add(move); mark(); }
function letGo(move) {
  if (!held.delete(move)) return;
  if (held.size === 0) send({ t: "stop" }); // at once, not after the dead-man
  mark();
}
function clearHeld() { const moving = held.size > 0; held.clear(); if (moving) send({ t: "stop" }); mark(); }

for (const b of document.querySelectorAll("#pad [data-move]")) {
  const move = b.dataset.move;
  b.addEventListener("pointerdown", (e) => { e.preventDefault(); b.setPointerCapture(e.pointerId); hold(move); });
  for (const end of ["pointerup", "pointercancel", "lostpointercapture"]) b.addEventListener(end, () => letGo(move));
  b.addEventListener("contextmenu", (e) => e.preventDefault());
}
document.addEventListener("keydown", (e) => {
  if (e.code === "Space") { e.preventDefault(); stopAll(); return; }
  const move = KEYS[e.code];
  if (!move || e.repeat || e.metaKey || e.ctrlKey || e.altKey) return;
  e.preventDefault();
  hold(move);
});
document.addEventListener("keyup", (e) => {
  if (e.code === "Space") { e.preventDefault(); return; } // a focused button must not take Space as a click
  if (KEYS[e.code]) letGo(KEYS[e.code]);
});
// A key let go outside the window is never heard: stop when the page is not in front.
window.addEventListener("blur", clearHeld);
document.addEventListener("visibilitychange", () => document.hidden && clearHeld());
window.addEventListener("pagehide", () => { clearHeld(); ws && ws.close(); });

// --- stop, stand / sit -------------------------------------------------------------

async function post(path) {
  const r = await fetch(path, { method: "POST" });
  return { r, body: await r.json().catch(() => ({})) };
}

async function stopAll() {
  held.clear(); mark(); send({ t: "stop" });
  try {
    const { body } = await post("/api/stop");
    body.sent ? say("Stop sent to the robot.") : say(`Stop NOT sent: ${body.error || "no route to the robot"}`, true);
  } catch { say("Stop failed: the server did not answer.", true); }
}

async function standSit() {
  if (held.size) return;
  say("…");
  try {
    const { r, body } = await post("/api/stand-sit");
    if (body.sent) say("Stand / Sit sent. Look at the robot before you press it again.");
    else say(`Stand / Sit NOT sent: ${body.detail || body.error || r.status}`, true);
  } catch { say("Stand / Sit failed: the server did not answer.", true); }
}

$("#stop").addEventListener("click", stopAll);
$("#posture").addEventListener("click", (e) => { e.currentTarget.blur(); standSit(); });
$("#stop").addEventListener("pointerup", (e) => e.currentTarget.blur());

// --- speed and state -----------------------------------------------------------------

// Shows the speed the robot gets for the moves held now, each axis in use.
// With nothing held it shows forward.
function drawSpeed() {
  const percent = Number($("#speed").value);
  $("#speed-note").hidden = percent <= 50; // above 50 % is faster than Cerber has walked
  let [vx, vy, yaw] = [0, 0, 0];
  for (const m of held) { const [x, y, w] = MOVES[m]; vx += x; vy += y; yaw += w; }
  if (!vx && !vy && !yaw) vx = 1;
  const at = (stick, full, unit) => (stick ? [`${(Math.min(1, Math.abs(stick)) * full * percent / 100).toFixed(2)} ${unit}`] : []);
  const text = fullStick
    ? [...at(vx, fullStick.vx, "m/s"), ...at(vy, fullStick.vy, "m/s"), ...at(yaw, fullStick.yaw, "rad/s")].join(" · ")
    : `${percent} %`;
  if ($("#speed-value").textContent !== text) $("#speed-value").textContent = text;
}
$("#speed").addEventListener("input", drawSpeed);
setInterval(drawSpeed, 100); // the moves held change the axis shown

function draw() { for (const b of document.querySelectorAll("#pad [data-move]")) b.disabled = !driving() || !free(); mark(); }

// --- after a lost link: the person's answer -----------------------------------------

$("#asked-seconds").textContent = LOOK_S;

async function answer(path, body, done) {
  try {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const got = await r.json().catch(() => ({}));
    if (got.sent) { say(done); $("#asked").hidden = true; }
    else say(`Not sent: ${got.detail || got.error || r.status}`, true);
  } catch { say("Not sent: the server did not answer.", true); }
  refresh();
}
$("#asked-stay").addEventListener("click", () => answer("/api/recovery/resume", {}, "You drive again."));
$("#held-drive").addEventListener("click", () => answer("/api/recovery/resume", {}, "You drive again. The phone's interview goes on."));
for (const b of document.querySelectorAll("#asked [data-look]")) {
  b.addEventListener("click", () => {
    const [x, y] = MOVES[b.dataset.look];
    const part = Number($("#speed").value) / 100;
    answer("/api/recovery/probe", { vx: x * part, vy: y * part, seconds: LOOK_S }, `The robot looks for connection for ${LOOK_S} s. STOP ends it.`);
  });
}

// With medbot --fleet the drive page is /console, and the fleet workspace is where the robot is verified.
if (location.pathname === "/console") $("#fleet-link").hidden = false;
else document.querySelector("fleet-clips")?.remove(); // drill clips are the fleet's (fleet-clips.js); not on the plain drive page

// medbot --fleet only: the page says that the robot's verification ended, and where to verify it again.
function accessEnded() {
  say("Robot access ended: the verification expired or was released, and the robot was stopped. "
    + "Open the fleet workspace (link above), verify Cerber 01 again, then open this console again.", true);
}

async function refresh() {
  try {
    const answer = await fetch("/api/status");
    if ((answer.status === 401 || answer.status === 403) && location.pathname === "/console") {
      pill($("#link"), answer.status === 401 ? "signed out" : "robot access ended", "bad");
      accessEnded();
      return;
    }
    const s = await answer.json();
    $("#robot").textContent = `${s.robot.host}:${s.robot.port}`;
    const was = recovery;
    recovery = s.robot.relay ? s.recovery.state : null;
    // A key held from before must not drive on when the link returns, or after the robot has walked back.
    if (s.robot.relay && (!s.link.heard || !free())) clearHeld();
    $("#asked").hidden = recovery !== "wait";
    $("#held").hidden = recovery !== "hold";
    if (recovery !== was) { draw(); if (recovery === "wait") say(""); } // the question replaces "Command not sent"
    const weak = s.recovery.quality !== null && s.recovery.quality < 0.7; // under 70 % of what we send is answered
    if (s.link.ok === false) pill($("#link"), "not on the robot's network", "bad");
    else if (s.robot.relay && !s.link.heard) pill($("#link"), "watchdog silent", "bad");
    else if (recovery === "back" && !s.recovery.leg) pill($("#link"), "link was lost · stopped, walks back if it stays lost", "bad");
    else if (recovery === "back") pill($("#link"), `link was lost · walking back, leg ${s.recovery.leg}`, "bad");
    else if (recovery === "listen") pill($("#link"), `link was lost · listening for the link after leg ${s.recovery.leg}`, "bad");
    else if (recovery === "wait") pill($("#link"), "walked back · waits for your answer", "bad");
    else if (recovery === "hold") pill($("#link"), "link was lost · stays with the person: interview", "bad");
    else if (recovery === "probe") pill($("#link"), "looking for connection", "bad");
    else if (s.robot.relay && weak) pill($("#link"), "weak link", "bad");
    else if (s.robot.relay) pill($("#link"), s.moving ? "walking · watchdog hears us" : "watchdog hears us", "ok");
    else if (s.link.ok) pill($("#link"), s.moving ? "walking" : "commands sent", "ok");
    else pill($("#link"), "nothing sent yet");
    $("#link").title = s.link.error || "";
    const cam = s.camera;
    const a = s.applied;
    $("#facts").textContent = [
      cam.ok ? (cam.streaming ? `camera streaming, ${cam.viewers} viewer(s)` : "camera not streaming") : `camera: ${cam.detail}`,
      a ? `sticks vx ${a[0].toFixed(2)} vy ${a[1].toFixed(2)} yaw ${a[2].toFixed(2)}` : "standing still",
      `dead-man ${s.deadman_ms} ms`,
      cameraSampleLabel,
    ].filter(Boolean).join("\n");
    if (!pc && cam.ok) watch();
  } catch {
    pill($("#link"), "server not answering", "bad");
  }
}

// --- live video (WHEP) ---------------------------------------------------------------

let pc = null, session = null, retryAt = 0;

let previousVideoStat = null, cameraSampleLabel = "", measuringCamera = false;
async function sampleCamera() {
  if (location.pathname !== "/console") return; // the fleet's camera metrics (medbot --fleet) only
  const conn = pc;
  if (!conn?.getStats || conn.connectionState !== "connected" || measuringCamera || document.hidden) return;
  measuringCamera = true;
  try {
    const reports = await conn.getStats();
    if (pc !== conn) return;
    let stat = null;
    reports.forEach(item => {
      if (item.type === "inbound-rtp" && (item.kind === "video" || item.mediaType === "video")
          && Number.isSafeInteger(item.framesDecoded)) stat = item;
    });
    if (!stat) return;
    const before = previousVideoStat;
    previousVideoStat = {connection: conn, id: stat.id, frames: stat.framesDecoded, at: stat.timestamp};
    if (before?.connection !== conn || before.id !== stat.id) return;
    const ms = Math.round(stat.timestamp - before.at), frames = stat.framesDecoded - before.frames;
    if (ms < 100 || ms > 30000 || frames < 0 || frames > 10000) return;
    const sample = {duration_ms: ms, frame_count: frames};
    if (stat.frameWidth > 0) sample.width = stat.frameWidth;
    if (stat.frameHeight > 0) sample.height = stat.frameHeight;
    cameraSampleLabel = (sample.width && sample.height ? sample.width + "×" + sample.height + " · " : "")
      + (frames * 1000 / ms).toFixed(1) + " decoded fps";
    await fetch("/api/fleet/cerber/camera/metrics", {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(sample),
      signal: AbortSignal.timeout(3000)});
  } catch { /* Camera telemetry is optional; keep the receiver running. */ }
  finally { measuringCamera = false; }
}
setInterval(sampleCamera, 4000);

function gathered(conn) {
  if (conn.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((done) => {
    conn.addEventListener("icegatheringstatechange", () => conn.iceGatheringState === "complete" && done());
    setTimeout(done, 2000);
  });
}

async function watch() {
  if (Date.now() < retryAt) return;
  retryAt = Date.now() + 5000;
  const conn = new RTCPeerConnection();
  pc = conn;
  $("#note").textContent = "Starting the camera…";
  conn.addTransceiver("video", { direction: "recvonly" });
  conn.addEventListener("track", (e) => {
    // Made here, not in the HTML: Safari paints nothing in a <video> it did not
    // see made in script (seen on Cerber in robot-bridge, 2026-11-26).
    const video = document.createElement("video");
    video.autoplay = true; video.muted = true; video.playsInline = true;
    video.srcObject = e.streams[0];
    $("#preview video")?.remove();
    $("#preview").prepend(video);
    video.play().catch(() => {});
    $("#preview").classList.add("playing");
  });
  conn.addEventListener("connectionstatechange", () => {
    if (["failed", "closed", "disconnected"].includes(conn.connectionState) && pc === conn) stopWatching("Video lost. Trying again…");
  });
  try {
    await conn.setLocalDescription(await conn.createOffer());
    await gathered(conn);
    const r = await fetch("/whep", { method: "POST", headers: { "Content-Type": "application/sdp" }, body: conn.localDescription.sdp });
    if (r.status !== 201) throw new Error(r.status === 404 ? "the camera does not answer" : `the server answered ${r.status}`);
    session = r.headers.get("Location");
    await conn.setRemoteDescription({ type: "answer", sdp: await r.text() });
  } catch (e) {
    if (pc === conn) stopWatching(`No video: ${e.message}. Trying again…`);
  }
}

function stopWatching(message) {
  if (!pc) return;
  pc.close(); pc = null;
  previousVideoStat = null; cameraSampleLabel = "";
  if (session) fetch(session, { method: "DELETE" }).catch(() => {});
  session = null;
  $("#preview video")?.remove();
  $("#preview").classList.remove("playing");
  $("#note").textContent = message;
}

drawSpeed();
draw();
connect();
refresh();
setInterval(refresh, 1000);
