import { startRecording, ambiguousCommand } from "../fleet-voice.js";
import { h } from "./menu/dom.js";
import { state, on } from "./state.js";
import { stepGoal } from "./site-walk.js";

const steps = { forward: [0.25, 0], back: [-0.25, 0], left: [0, 0.25], right: [0, -0.25] };
const directions = [...Object.keys(steps), "stop"];

// Common short instructions also work during an offline rehearsal. Other phrasings go to Gemini.
function direct(text) {
  const words = text.toLowerCase().trim().replace(/[.,!?]/g, "").replace(/^(please |can you |could you )+/, "").replace(/ please$/, "");
  const match = /^(?:(?:move|go|drive|step|walk) (?:(?:the )?(?:robot|cerber|simulator) )?)?(?:to (?:the |your )?)?(right|left|forward|forwards|ahead|back|backward|backwards|stop)$/.exec(words);
  if (match) return { forwards: "forward", ahead: "forward", backward: "back", backwards: "back" }[match[1]] || match[1];
  return /^(stop|halt|pause)( the (robot|simulator|walk))?$/.test(words) ? "stop" : null;
}

export function mountSteering(host, id, { goto, stop }) {
  const base = "/api/fleet/" + encodeURIComponent(id) + "/voice/";
  const consent = h("input", { type: "checkbox" });
  const text = h("input", { type: "text", maxlength: "350", "aria-label": "Steering command" });
  const record = h("button", { type: "button", class: "button", text: "Record command" });
  const preview = h("button", { type: "button", class: "button", text: "Preview command" });
  const confirm = h("button", { type: "button", class: "button button--go", hidden: true });
  const note = h("p", { class: "controls__why", role: "status" });
  const card = h("section", { class: "sec steering", "aria-label": "Voice steering" },
    h("h2", { text: "Voice steering" }),
    h("label", {}, consent, " Share command audio with Gradium and command text with Gemini."),
    text, h("div", { class: "odom__place" }, record, preview, confirm), note);
  host.append(card);
  let access = null, version = 0, pending = null, take = null, busy = false, closed = false, lastCheck = 0;

  function show() {
    const enabled = !!access && state.online && consent.checked && !closed;
    consent.disabled = !access || !state.online;
    text.disabled = !enabled || busy;
    record.disabled = !enabled || (busy && !take);
    record.textContent = take ? "Stop recording" : "Record command";
    preview.disabled = !enabled || busy || !text.value.trim();
    confirm.hidden = !enabled || !pending;
    confirm.disabled = busy;
  }
  function clear() {
    version++;
    pending = null;
    if (take) take.stop().catch(() => {});
    take = null;
    busy = false;
    note.textContent = "";
    show();
  }
  function setAccess(value) {
    if (access !== value) {
      if (access) { consent.checked = false; text.value = ""; }
      access = value; clear();
      if (!access) note.textContent = "Voice steering needs an active exercise and verified robot access.";
    }
  }
  async function read(path, options) {
    const res = await fetch(base + path, { cache: "no-store", ...options });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "The service is unavailable.");
    return data;
  }
  async function check() {
    const seq = ++lastCheck;
    try {
      const result = await read("access");
      if (seq !== lastCheck || closed) return null;
      setAccess(result.context);
      return access;
    } catch { if (seq === lastCheck) setAccess(null); return null; }
  }
  async function propose(v) {
    const words = text.value.trim();
    if (!words || ambiguousCommand(words)) throw new Error("Give one unambiguous movement or stop command.");
    let d = direct(words);
    if (!d) {
      const reply = await read("intent", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: "Volunteer", text: words, drill_consent: true }) });
      d = directions.find((name) => reply.intent === "motion:" + name);
    }
    if (v !== version) return;
    if (!d) throw new Error("Use one direction or stop. The simulator is waiting.");
    pending = { action: d, words, access };
    confirm.textContent = d === "stop" ? "Confirm stop" : "Confirm 25 cm " + d;
    note.textContent = "Review the proposed simulator command.";
  }
  async function start(audio) {
    if (take) { await take.stop().catch(() => {}); return; }
    if (busy || !state.online || !consent.checked || !(await check())) return;
    if (busy || !state.online || !consent.checked || closed) return;
    clear();
    const v = version;
    busy = true;
    show();
    try {
      if (audio) {
        note.textContent = "Requesting microphone access…";
        const recording = await startRecording();
        if (v !== version) { await recording.stop(); return; }
        take = recording;
        show();
        note.textContent = "Recording up to 12 seconds.";
        const pcm = await recording.finished;
        if (v !== version) return;
        take = null;
        show();
        note.textContent = "Transcribing the command…";
        const result = await read("transcribe?drill_consent=true", { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: pcm });
        if (v !== version) return;
        text.value = result.text.slice(0, 350);
      }
      note.textContent = "Interpreting the command…";
      await propose(v);
    } catch (error) { if (v === version) note.textContent = error.message; }
    finally { if (v === version) { take = null; busy = false; show(); } }
  }
  confirm.onclick = async () => {
    const item = pending;
    if (busy || !item || !state.online || !consent.checked) return;
    busy = true; show();
    const fresh = await check();
    if (pending !== item || !fresh || fresh !== item.access || text.value.trim() !== item.words || !state.online || !consent.checked) {
      clear(); return;
    }
    clear();
    const pose = state.twin?.pose;
    let ok = (item.action === "stop" || !!pose) && stop();
    if (ok && item.action !== "stop") {
      const target = stepGoal(pose, ...steps[item.action]);
      ok = goto(target.x, target.y);
    }
    note.textContent = ok ? "Command sent to the simulator." : "Simulator control is unavailable.";
  };
  consent.onchange = clear;
  text.oninput = clear;
  record.onclick = () => void start(true);
  preview.onclick = () => void start(false);
  const off = on("online", (online) => { if (!online) clear(); else show(); });
  const timer = setInterval(() => void check(), 2500);
  window.addEventListener("pagehide", () => {
    closed = true; clearInterval(timer); off(); clear();
  }, { once: true });
  show(); void check();
  return card;
}
