// The fire drill's card in the menu (docs/drill.md): start a drill (a click on the map is the fire), play,
// pause, 1x to 8x, the time line with its events, Reset, what the drill shows now, and the drill's own log.
// A SIMULATION, said on the card, on the banner over the scene, and on every line of its log.

import { state, on } from "../state.js";
import { h, put } from "../menu/dom.js";
import { placeFire, cancel, play, setSpeed, seek, reset, SPEEDS } from "./index.js";
import { clock, tickWords, DURATION_S } from "./model.js";
import { pathWords } from "../scene/fx/geom.js";
import { CARD_STYLE } from "./style.js";

// Play and pause: one empty span, drawn in CSS (drill/style.js) by the button's data-icon.
const icon = () => h("span", { class: "drill-play__icon", "aria-hidden": "true" });
const mark = () => h("span", { class: "drill-mark", text: "Simulation" });

export function createDrillCard() {
  document.head.append(h("style", { text: CARD_STYLE }));

  // --- not running ---------------------------------------------------------------------------
  const intro = h("p", { class: "drill-intro", text: "The building's fire systems, simulated: fire, smoke and heat spread, detectors trip, sprinklers open, the alarm sounds. The way out avoids the smoke." });
  const startBtn = h("button", { class: "button", type: "button", text: "Start a fire drill", onclick: () => placeFire() });
  const asking = h("p", { class: "drill-ask", role: "status" });
  const cancelBtn = h("button", { class: "button", type: "button", text: "Cancel", onclick: () => cancel() });
  const askRow = h("div", { class: "drill-ask__row" }, asking, cancelBtn);
  const why = h("p", { class: "drill-why", role: "alert" });

  // --- running -------------------------------------------------------------------------------
  const playBtn = h("button", { class: "drill-play", type: "button", onclick: () => play() });
  const now = h("span", { class: "drill-clock__now" });
  const whole = h("span", { class: "drill-clock__whole", text: " / " + clock(DURATION_S) });
  const speeds = SPEEDS.map((v) => h("button", { class: "seg__one", type: "button", role: "radio", text: v + "×", "aria-label": v + " times", onclick: () => setSpeed(v) }));
  const speedRow = h("div", { class: "seg drill-speed", role: "radiogroup", "aria-label": "Drill speed" }, ...speeds);
  const timeRow = h("div", { class: "drill-time" }, playBtn, h("span", { class: "drill-clock", "aria-live": "off" }, now, whole), speedRow);

  const done = h("div", { class: "drill-line__done" });
  const ticks = h("div", { class: "drill-line__ticks" });
  const range = h("input", { class: "drill-line__range", type: "range", min: "0", max: String(DURATION_S), step: "1", value: "0", "aria-label": "Drill time" });
  range.addEventListener("input", () => seek(Number(range.value)));
  const line = h("div", { class: "drill-line" }, h("div", { class: "drill-line__track" }, done), ticks, range);
  const events = h("ol", { class: "drill-events", "aria-label": "Events of the drill" });

  const fact = (name) => { const v = h("dd"); return [h("dt", { text: name }), v, v]; };
  const [fireT, fireV] = fact("Fire"), [smokeT, smokeV] = fact("Smoke"), [alarmT, alarmV] = fact("Alarm"), [wayT, wayV] = fact("Way out"), [sysT, sysV] = fact("Systems");
  const facts = h("dl", { class: "drill-facts" }, fireT, fireV, smokeT, smokeV, alarmT, alarmV, wayT, wayV, sysT, sysV);
  const resetBtn = h("button", { class: "button", type: "button", text: "Reset", onclick: () => reset() });
  const note = h("p", { class: "drill-note", text: "Made-up layout: this is not the building's fire plan. The numbers marked ASSUMED are in docs/drill.md." });
  const running = h("div", { class: "drill-run", hidden: true }, timeRow, line, events, facts, h("div", { class: "drill-foot" }, resetBtn), note);

  // --- the drill's log ----------------------------------------------------------------------------
  const logList = h("ol", { class: "drill-log" });
  const logNote = h("p", { class: "drill-note", text: "The panel cannot write to the mission log from the page, so the drill's log (drill.started, drill.event, drill.ended, each simulated) stays here. Nothing of it reaches the robot or the hub." });
  const logBox = h("details", { class: "drill-logbox", hidden: true }, h("summary", { text: "Drill log" }), logList, logNote);

  // The state at the right of the section's header (fold.js): off, placing, running.
  const phaseWord = h("span", { class: "sec__aside drill-state", text: "Off" });
  let shownEvents = null, shownLog = 0;
  function show() {
    const d = state.drill, phase = d.phase;
    put(phaseWord, { off: "Off", placing: "Place the fire", working: "Working…", failed: "Failed" }[phase] || (phase === "ready" ? (d.playing ? "Running " : "Paused ") + clock(d.t) : phase));
    intro.hidden = startBtn.hidden = !(phase === "off" || phase === "failed");
    startBtn.textContent = phase === "failed" ? "Try again" : "Start a fire drill";
    askRow.hidden = !(phase === "placing" || phase === "working");
    cancelBtn.hidden = phase !== "placing";
    put(asking, phase === "placing" ? "Click the map where the fire starts. Esc cancels." : phase === "working" ? "Working out the drill…" : "");
    why.hidden = phase !== "failed";
    put(why, d.why || "");
    running.hidden = phase !== "ready";
    // The log: kept after Reset, until the next drill.
    const log = d.log || [];
    logBox.hidden = !log.length;
    if (log.length < shownLog) { logList.replaceChildren(); shownLog = 0; }
    for (const l of log.slice(shownLog)) logList.prepend(h("li", { class: "drill-log__line", "data-kind": l.kind }, h("span", { class: "drill-log__sim", text: "SIM" }), h("time", { text: clock(l.t) }), h("span", { text: l.text })));
    shownLog = log.length;
    if (phase !== "ready") return;

    if (playBtn.dataset.icon !== String(d.playing)) { playBtn.dataset.icon = String(d.playing); playBtn.replaceChildren(icon()); }
    playBtn.setAttribute("aria-label", d.playing ? "Pause" : "Play");
    put(now, clock(d.t));
    speeds.forEach((b, i) => { const on_ = SPEEDS[i] === d.speed; b.setAttribute("aria-checked", String(on_)); b.tabIndex = on_ ? 0 : -1; });
    if (document.activeElement !== range) range.value = String(Math.round(d.t));
    done.style.width = (100 * d.t) / d.duration + "%";
    if (shownEvents !== d.events) {
      shownEvents = d.events;
      const shown = d.events.filter((e) => e.kind !== "end");
      ticks.replaceChildren(...shown.map((e) => h("button", {
        class: "drill-tick drill-tick--" + e.kind, type: "button", style: "left:" + (100 * e.t) / d.duration + "%", title: tickWords(e), "aria-label": tickWords(e), tabindex: "-1",
        onclick: () => seek(e.t),
      })));
      // The chips: the first detector, the alarm, each head, the fire held. Every detector is a tick on the line.
      const key = shown.filter((e) => e.kind !== "fire" && (e.kind !== "detector" || e.n === 1));
      const more = shown.filter((e) => e.kind === "detector" && e.n > 1).length;
      events.replaceChildren(...key.map((e) => h("li", { class: "drill-event drill-event--" + e.kind, "data-t": String(e.t) },
        h("button", { type: "button", text: tickWords(e), onclick: () => seek(e.t) }))),
        ...(more ? [h("li", { class: "drill-event drill-event--more", "data-t": "Infinity" }, h("span", { text: "+ " + more + " more detectors on the line" }))] : []));
    }
    for (const li of events.children) li.classList.toggle("is-past", Number(li.dataset.t) <= d.t);
    for (const b of ticks.children) b.classList.toggle("is-past", parseFloat(b.style.left) <= (100 * d.t) / d.duration);
    showFrame();
  }

  function showFrame() {
    const d = state.drill, f = state.drillFrame;
    if (d.phase !== "ready") return;
    if (!f) { put(fireV, "–"); return; }
    const held = d.events.find((e) => e.kind === "controlled" && e.t <= f.time);
    put(fireV, f.q < 5 ? "out" : Math.round(f.q) + " kW, " + (held ? "held by head " + held.n + ", dying down" : "growing"));
    put(smokeV, f.closedM2 > 0.5 ? "closes " + Math.round(f.closedM2) + " m² of floor to people" : "not thick anywhere yet");
    put(alarmV, f.alarm ? "sounding since " + clock(d.alarmAt) : d.alarmAt != null ? "at " + clock(d.alarmAt) : "not in this drill");
    const r = state.drillRoute;
    put(wayV, !d.exits.length ? "no exit on this map" : !r ? "–" : pathWords(r.place.name, r.path_m, { smoky: r.smoky, closed: r.closed }));
    wayV.classList.toggle("is-warn", !!(r && (r.smoky || r.closed)));
    put(sysV, f.open.length + " of " + d.heads.length + " heads open · " + f.tripped.length + " of " + d.detectors.length + " detectors tripped");
  }

  on("drill", show);
  on("drillFrame", showFrame);
  on("drillRoute", showFrame);
  show();

  return h("section", { class: "sec drill-sec" },
    h("div", { class: "sec__head" }, h("h2", { text: "Fire drill" }), mark(), phaseWord),
    intro, startBtn, askRow, why, running, logBox);
}
