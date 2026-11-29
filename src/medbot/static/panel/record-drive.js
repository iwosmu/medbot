// Camera recording (R to start, F or Esc to stop) + manual drive by keys: W forward, S back, A and D turn, Q and E
// sideways, Space = STOP. In the Focus view a bar shows the same as buttons, with the arrow keys too. On the plain
// panel there is no bar: the letters drive all the same (the operator asked for that), the arrows stay the page's
// own, and the drive socket is taken at the first drive key, not before. No key both records and moves the robot.
// Kept separate from voice/ so voice/ stays strictly isolated from drive routes (tests/test_voice.py).

import { h, put, typing } from "./menu/dom.js";
import { emit } from "./state.js";

const STYLE = `
.rec-ctl { display: flex; align-items: center; gap: 8px; }
.rec-btn {
  display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 10px;
  border: 1px solid var(--line); border-radius: 99px; background: var(--surface-2);
  color: var(--text); font: 600 12px/1 var(--font); cursor: pointer;
}
.rec-btn.is-on { border-color: var(--bad-strong); background: var(--bad-strong); color: #fff; }
.rec-btn kbd {
  padding: 1px 5px; border-radius: 4px; border: 1px solid currentColor; opacity: .75;
  font: 600 10px/1.1 var(--font);
}
.rec-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--bad-strong); }
.rec-btn.is-on .rec-dot { background: #fff; animation: rec-pulse 1s ease-in-out infinite; }
@keyframes rec-pulse { 0%, 100% { opacity: 1; } 50% { opacity: .25; } }
.rec-note { font-size: 12px; color: var(--text-2); max-width: 260px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
/* The small card (and Larger): Record is one of the head's quiet links, so the title, Record, Focus, Larger and
   Hide share one line. No key, no "Saved …" note: the Focus view shows both, and the panel's line says where
   the file went. Recording, it is the red dot and the time. */
.call:not(.is-focus) .rec-ctl { flex: none; }
.call:not(.is-focus) .rec-note, .call:not(.is-focus) .rec-btn kbd { display: none; }
.call:not(.is-focus) .rec-btn { height: auto; gap: 5px; padding: 0; border: 0; background: none; font: 500 12px/1.2 var(--font); white-space: nowrap; }
.call:not(.is-focus) .rec-btn:hover .rec-word { text-decoration: underline; }
.call:not(.is-focus) .rec-btn.is-on { background: none; color: var(--bad-strong); font-weight: 600; font-variant-numeric: tabular-nums; }
.call:not(.is-focus) .rec-btn.is-on .rec-dot { background: var(--bad-strong); }
.call:not(.is-focus) .rec-btn.is-on .rec-word { display: none; }

.fdrive {
  display: none; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px;
  padding: 10px 16px; border-top: 1px solid var(--line); background: var(--surface);
  grid-column: 1 / 2;
}
/* Focus view: the camera left with the drive bar under it, the conversation right over both rows. Each has its
   own cell: left to itself, the grid puts the tall conversation in the first column and the camera in the second. */
.call.is-focus { grid-template-rows: auto minmax(0, 1fr) auto; }
.call.is-focus .call__view { grid-column: 1; grid-row: 2; }
.call.is-focus .call__body { grid-column: 2; grid-row: 2 / 4; }
.call.is-focus .fdrive { display: flex; grid-column: 1; grid-row: 3; }
.fdrive__pad { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.fdrive__btn {
  display: inline-flex; align-items: center; gap: 5px; height: 34px; padding: 0 10px;
  border: 1px solid var(--line); border-radius: var(--radius-s); background: var(--surface-2);
  color: var(--text); font: 600 12px/1 var(--font); user-select: none; touch-action: none; cursor: pointer;
}
.fdrive__btn.is-held { background: var(--accent-strong); border-color: var(--accent-strong); color: #fff; }
.fdrive__btn kbd { padding: 1px 4px; border: 1px solid currentColor; border-radius: 4px; opacity: .7; font: 600 10px/1 var(--font); }
.fdrive__stop {
  height: 34px; padding: 0 14px; border: 0; border-radius: var(--radius-s);
  background: var(--text); color: #fff; font: 700 12px/1 var(--font); cursor: pointer;
}
.fdrive__say { flex-basis: 100%; font-size: 12px; color: var(--text-2); }
.fdrive__say.is-bad { color: var(--bad-strong); font-weight: 600; }
.fdrive__posture {
  height: 34px; padding: 0 12px; border: 1px solid var(--line); border-radius: var(--radius-s);
  background: var(--surface-2); color: var(--text); font: 600 12px/1 var(--font); cursor: pointer;
}
.fdrive__posture:disabled { opacity: .5; cursor: default; }
.fdrive__right { display: inline-flex; align-items: center; gap: 12px; font-size: 12px; color: var(--text-2); }
.fdrive__speed { display: inline-flex; align-items: center; gap: 6px; }
.fdrive__speed input { width: 84px; accent-color: var(--accent-strong); }
.fdrive__hints { display: inline-flex; gap: 8px; }
.fdrive__hints kbd { padding: 1px 5px; border: 1px solid var(--line); border-radius: 4px; background: var(--surface-2); color: var(--text); font: 600 11px/1.2 var(--font); }
@media (max-width: 900px) {
  .call.is-focus .call__view, .call.is-focus .call__body, .call.is-focus .fdrive { grid-column: 1 / -1; grid-row: auto; }
  .rec-note { display: none; } /* a narrow head has room for the button only; the panel's line says where the file went */
  .rec-ctl { flex: none; }
}
`;

const MOVES = {
  forward: [1, 0, 0],
  back: [-1, 0, 0],
  left: [0, 1, 0],
  right: [0, -1, 0],
  "turn-left": [0, 0, 1],
  "turn-right": [0, 0, -1],
};
const KEY_TO_MOVE = {
  KeyW: "forward",
  KeyS: "back",
  KeyA: "turn-left",
  KeyD: "turn-right",
  ArrowUp: "forward",
  ArrowDown: "back",
  ArrowLeft: "turn-left",
  ArrowRight: "turn-right",
  KeyQ: "left",
  KeyE: "right",
};

// The keys that drive on the plain panel too. The arrows do not: there they scroll, and move in lists and choices.
const PLAIN_KEYS = new Set(["KeyW", "KeyS", "KeyA", "KeyD", "KeyQ", "KeyE"]);

function fmtTime(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export function createRecordDrive() {
  const card = document.getElementById("call");
  if (!card) return;
  const head = card.querySelector(".call__head");
  if (!head) return;

  card.append(h("style", { text: STYLE }));

  // --- Camera + voice audio recorder (R = start, F or Esc = stop) ------------------------
  let recState = { recording: false, seconds: 0, file: null, last_file: null, folder: "" };
  let busy = false;
  let pollId = 0;

  const recDot = h("span", { class: "rec-dot", "aria-hidden": "true" });
  const recWord = h("span", { class: "rec-word", text: "Record" });
  const recTime = h("span", { class: "rec-time" });
  const recLabel = h("span", { class: "rec-label" }, recWord, recTime);
  const recKey = h("kbd", { text: "R" });
  const recBtn = h("button", {
    class: "rec-btn", id: "rec-toggle", type: "button",
    title: "Record raw camera + voice audio to folder (R to start, F to stop)",
    onclick: (e) => { e.currentTarget.blur(); recState.recording ? stopRec() : startRec(); },
  }, recDot, recLabel, recKey);
  const recNote = h("span", { class: "rec-note", id: "rec-note" });
  const recWrap = h("div", { class: "rec-ctl" }, recNote, recBtn);
  head.insertBefore(recWrap, head.children[1] || null);

  function renderRec() {
    recBtn.classList.toggle("is-on", !!recState.recording);
    if (recState.recording) {
      put(recWord, "REC ");
      put(recTime, fmtTime(recState.seconds));
      recBtn.setAttribute("aria-label", "Stop recording, " + fmtTime(recState.seconds));
      put(recKey, "F");
      put(recNote, recState.file || "");
    } else {
      put(recWord, "Record");
      put(recTime, "");
      recBtn.removeAttribute("aria-label");
      put(recKey, "R");
      put(recNote, recState.error ? recState.error : recState.last_file ? `Saved ${recState.last_file}` : "");
    }
  }

  async function syncRec() {
    try {
      const r = await fetch("/api/record", { cache: "no-store" });
      if (!r.ok) return;
      recState = await r.json();
      renderRec();
      if (recState.recording && !pollId) pollId = setInterval(syncRec, 1000);
      if (!recState.recording && pollId) { clearInterval(pollId); pollId = 0; }
    } catch {}
  }

  async function startRec() {
    if (busy || recState.recording) return;
    busy = true;
    try {
      const r = await fetch("/api/record/start", { method: "POST" });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        emit("say", { text: data.detail || "Could not start recording", kind: "warn" });
      } else {
        recState = data;
        renderRec();
        if (!pollId) pollId = setInterval(syncRec, 1000);
        emit("say", { text: `Recording camera + audio to ${data.folder}`, kind: "info" });
      }
    } catch {
      emit("say", { text: "Recording request failed", kind: "warn" });
    } finally {
      busy = false;
    }
  }

  async function stopRec() {
    if (busy || !recState.recording) return;
    busy = true;
    put(recWord, "");
    put(recTime, "Saving…");
    try {
      const r = await fetch("/api/record/stop", { method: "POST" });
      const data = await r.json().catch(() => ({}));
      if (pollId) { clearInterval(pollId); pollId = 0; }
      recState = data;
      renderRec();
      if (data.last_path) emit("say", { text: `Saved ${data.last_path}`, kind: "info" });
      else if (data.error) emit("say", { text: data.error, kind: "warn" });
    } finally {
      busy = false;
    }
  }

  // --- Manual driving (W A S D, Q/E, Space = STOP; in the Focus view the arrows and the bar too) -----
  let ws = null;
  let tick = 0;
  let idle = 0;
  const held = new Set();
  const buttons = new Map();
  let speedScale = 0.3;
  let lost = false; // the socket this page held was closed under it: it is taken again without a key

  const inFocus = () => document.body.classList.contains("is-interview-focus");
  const driveSay = h("div", { class: "fdrive__say", id: "fdrive-say", role: "status" });
  function say(text, bad) {
    put(driveSay, text);
    driveSay.classList.toggle("is-bad", !!bad);
    // Out of the Focus view the bar is not shown: a key that did not drive must still be told.
    if (bad && !inFocus()) emit("say", { text, kind: "warn" });
  }

  function ensureWs() {
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const sock = new WebSocket(`${proto}://${location.host}/ws/drive`);
    ws = sock;
    sock.onmessage = (e) => {
      let m = null;
      try { m = JSON.parse(e.data); } catch { return; }
      if (m.t === "hello") { lost = false; say("This page drives the robot."); }
      else if (m.t === "link") say(`Command not sent: ${m.error || "no route to the robot"}`, true);
      else if (m.t === "rejected") say(`The server refused a message: ${m.reason}`, true);
    };
    sock.onclose = (e) => {
      if (ws !== sock) return;
      ws = null;
      if (held.size) { held.clear(); markButtons(); }
      // One page drives at a time (the server closes a second socket with 4409). The Drive page takes the socket
      // when it opens, so with that tab open this bar cannot drive: say so, a silent bar looks broken.
      if (e.code === 4409 || e.code === 4403) {
        lost = false;
        say(e.code === 4409 ? "Another tab drives the robot. Close the Drive page tab; this page takes over by itself." : "Robot access ended.", true);
        return;
      }
      // The server went away (a restart) or the network dropped: said once, and the socket is taken again by itself.
      if (!lost) say("Not connected to the robot's drive socket. Connecting again…", true);
      lost = true;
    };
    sock.onerror = () => {};
    if (!tick) tick = setInterval(driveTick, 50);
  }
  // The socket is taken when the Focus view is up, not at the first key: the bar then says at once who drives.
  setInterval(() => { if ((inFocus() || lost) && !document.hidden) ensureWs(); }, 2000);
  if (inFocus()) ensureWs();

  let postureBusy = false;
  async function standSit(btn) {
    if (postureBusy || held.size) return;
    postureBusy = true;
    if (btn) btn.disabled = true;
    say("…");
    try {
      const r = await fetch("/api/stand-sit", { method: "POST" });
      const body = await r.json().catch(() => ({}));
      if (body.sent) {
        say("Stand / Sit sent. Look at the robot before you press it again.");
        if (!inFocus()) emit("say", { text: "Stand / Sit sent. Look at the robot before you press it again.", kind: "info" }); // the P key, with no bar to say it
      } else say(`Stand / Sit NOT sent: ${body.detail || body.error || r.status}`, true);
    } catch {
      say("Stand / Sit failed: the server did not answer.", true);
    } finally {
      postureBusy = false;
      if (btn) btn.disabled = false;
    }
  }

  function sendDrive(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
  }

  function clip(v) { return Math.max(-1, Math.min(1, v)); }

  function driveTick() {
    if (held.size === 0) {
      if (ws && ws.readyState === WebSocket.OPEN) {
        if (++idle >= 10) { idle = 0; sendDrive({ t: "ping" }); }
      }
      return;
    }
    idle = 0;
    let vx = 0, vy = 0, yaw = 0;
    for (const m of held) {
      const v = MOVES[m];
      if (!v) continue;
      vx += v[0]; vy += v[1]; yaw += v[2];
    }
    sendDrive({ t: "cmd", vx: clip(vx * speedScale), vy: clip(vy * speedScale), yaw: clip(yaw * speedScale) });
  }

  function markButtons() {
    for (const [move, btn] of buttons) btn.classList.toggle("is-held", held.has(move));
  }

  function pressMove(move) {
    ensureWs();
    held.add(move);
    markButtons();
    driveTick();
  }

  function releaseMove(move) {
    if (!held.delete(move)) return;
    markButtons();
    if (held.size === 0) sendDrive({ t: "stop" });
  }

  function stopDrive() {
    const was = held.size > 0;
    held.clear();
    markButtons();
    if (was) sendDrive({ t: "stop" });
    fetch("/api/stop", { method: "POST" }).catch(() => {});
  }

  function makePadBtn(move, label, kbd) {
    const btn = h("button", { class: "fdrive__btn", type: "button" }, label, h("kbd", { text: kbd }));
    btn.addEventListener("pointerdown", (e) => { e.preventDefault(); btn.setPointerCapture(e.pointerId); pressMove(move); });
    for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) btn.addEventListener(ev, () => releaseMove(move));
    buttons.set(move, btn);
    return btn;
  }

  const speedOut = h("span", { text: "30%" });
  const speedIn = h("input", {
    type: "range", min: "10", max: "100", step: "10", value: "30", "aria-label": "Drive speed",
    oninput: (e) => { speedScale = Number(e.target.value) / 100; put(speedOut, `${e.target.value}%`); },
  });
  // - and = : slower and faster, a tenth of the full stick at a time. Told as a line, since the slider may be hidden.
  function stepSpeed(by) {
    const next = Math.min(100, Math.max(10, Number(speedIn.value) + by));
    speedIn.value = String(next);
    speedScale = next / 100;
    put(speedOut, `${next}%`);
    emit("say", { text: `Drive speed ${next}%`, kind: "info" });
  }
  const stopBtn = h("button", { class: "fdrive__stop", type: "button", text: "STOP", onclick: (e) => { e.currentTarget.blur(); stopDrive(); } });
  const driveBar = h("div", { class: "fdrive", "aria-label": "Manual drive and shortcuts" },
    h("div", { class: "fdrive__pad" },
      makePadBtn("left", "Left", "Q"),
      makePadBtn("forward", "Fwd", "W"),
      makePadBtn("back", "Back", "S"),
      makePadBtn("right", "Right", "E"),
      makePadBtn("turn-left", "Turn L", "A"),
      makePadBtn("turn-right", "Turn R", "D"),
      stopBtn,
      h("button", { class: "fdrive__posture", type: "button", text: "Stand / Sit", title: "Stand up or sit down: the same command as the Drive page's button", onclick: (e) => { e.currentTarget.blur(); standSit(e.currentTarget); } }),
    ),
    h("div", { class: "fdrive__right" },
      h("label", { class: "fdrive__speed" }, "Speed", speedIn, speedOut),
      h("span", { class: "fdrive__hints" },
        h("span", {}, h("kbd", { text: "X" }), " Cerber"),
        h("span", {}, h("kbd", { text: "R" }), " Rec"),
        h("span", {}, h("kbd", { text: "F" }), " Stop rec"),
      ),
    ),
    driveSay,
  );
  card.append(driveBar);

  document.addEventListener("keydown", (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
    if (e.code === "KeyR" && !e.repeat) {
      e.preventDefault();
      startRec();
      return;
    }
    if ((e.code === "KeyF" || e.code === "Escape") && recState.recording && !e.repeat) {
      e.preventDefault();
      stopRec();
      return;
    }
    if (e.code === "Space") {
      // In the Focus view Space is this bar's STOP. On the plain panel it is the menu's Stop (menu/cerber.js);
      // a page that has driven by keys lets its own keys go and sends the drive page's stop as well.
      if (inFocus()) e.preventDefault();
      if (inFocus() || ws) stopDrive();
      return;
    }
    // P: Stand / Sit, the same toggle as the Focus bar's button. Not while a move key is held (standSit checks).
    if (e.code === "KeyP") {
      if (!e.repeat) { e.preventDefault(); standSit(); }
      return;
    }
    if (e.code === "Minus" || e.code === "Equal") {
      if (!e.repeat) stepSpeed(e.code === "Equal" ? 10 : -10);
      return;
    }
    const move = KEY_TO_MOVE[e.code];
    if (!move || e.repeat) return;
    if (!inFocus() && !PLAIN_KEYS.has(e.code)) return;
    e.preventDefault();
    pressMove(move);
  });

  document.addEventListener("keyup", (e) => {
    const move = KEY_TO_MOVE[e.code];
    if (move) releaseMove(move);
  });
  addEventListener("blur", () => { if (held.size) { held.clear(); markButtons(); sendDrive({ t: "stop" }); } });
  document.addEventListener("visibilitychange", () => { if (document.hidden && held.size) { held.clear(); markButtons(); sendDrive({ t: "stop" }); } });

  syncRec();
}
