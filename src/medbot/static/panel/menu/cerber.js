// The top of the menu: whether the simulation runs, how full the simulated
// battery is, how good the simulated signal, what the simulated Cerber does
// and where, and the two controls: Stop and how fast simulated time runs.
//
// Every number the twin makes up carries the word "simulated"; the laptop's
// own wifi, read from macOS, says "measured" (CONTRACTS.md §6). The word
// comes from the number's own "source", so a made-up one (the mock's wifi)
// can never read as measured.

import { canMove, createFleetNav, fleetHref } from "../fleet-panel.js";
import { state, on } from "../state.js";
import * as api from "../api.js";
import { h, put, typing } from "./dom.js";
import { num, place, MODES } from "./words.js";

const SCALES = [1, 2, 4, 8];

// The small word beside a number: "measured" only for what says so itself, "simulated" for everything else.
function mark(source = "sim") {
  const node = h("span", { class: "mark" });
  node.say = (from) => {
    const real = from === "measured";
    node.classList.toggle("mark--real", real);
    put(node, real ? "measured" : "simulated");
  };
  node.say(source);
  return node;
}

// --- the header: one name, one quiet line -------------------------------------------

export function createHeader() {
  const lamp = h("i", { class: "lamp" });
  const line = h("span");
  const away = h("a", { class: "link head__away", href: fleetHref, text: "Fleet workspace", title: "Robot access, handoffs and mission activity" });
  const head = h("header", { class: "head" },
    h("h1", { text: "Cerber" }),
    away,
    h("p", { class: "head__status" }, lamp, line), createFleetNav());

  // The lamp is this page's socket to the simulation, and says only that. Whether the real Cerber is
  // switched on, where it is and how its link is, nothing here knows.
  const status = head.querySelector(".head__status");
  status.title = "The simulation in medbot answers this page. Nothing here knows where the real Cerber is.";

  function show() {
    lamp.classList.toggle("is-on", state.online);
    if (state.map?.schematicModel) { put(line, state.map.name + " · training schematic"); return; }
    put(line, (state.online ? "Simulation running" : "Simulation not connected") + " · " + (state.map ? state.map.name : "no map"));
  }
  on("online", show);
  on("map", show);
  show();
  return head;
}

// --- battery, signal, state ----------------------------------------------------------

export function createReadings() {
  // Battery: the percent large, a thin bar, and what is used and left.
  const pct = h("span", { class: "battery__pct", text: "–" });
  const fill = h("i");
  const bar = h("div", { class: "bar", role: "img", "aria-label": "Battery" }, fill);
  const used = h("p", { class: "reading__more", text: " " });
  const batteryMark = mark(), signalMark = mark(), wifiMark = mark(), doingMark = mark();
  const battery = h("div", { class: "reading battery" },
    h("p", { class: "reading__name" }, "Battery", batteryMark),
    h("p", { class: "battery__value" }, pct, h("span", { class: "battery__unit", text: "%" })),
    bar, used);

  // Signal: four bars, the dBm, the walls between Cerber and the access point.
  const bars = h("span", { class: "bars", role: "img" }, h("i"), h("i"), h("i"), h("i"));
  const dbm = h("span", { class: "signal__dbm", text: "–" });
  const walls = h("p", { class: "reading__more", text: " " });
  const wifi = h("p", { class: "reading__more wifi", hidden: true });
  const wifiText = h("span");
  wifi.append(wifiText, wifiMark);
  const signal = h("div", { class: "reading signal" },
    h("p", { class: "reading__name" }, "Signal", signalMark),
    h("p", { class: "signal__value" }, bars, dbm),
    walls, wifi);

  // Movement: what the twin does, in a word; where it is; how far it has walked. All of it is the
  // simulation's, and marked so as the battery and the signal are: "Walking" must not read as Cerber walking.
  const mode = h("p", { class: "mode", text: "Waiting for the simulation" });
  const where = h("p", { class: "reading__more", text: " " });
  const doing = h("div", { class: "reading doing" }, h("p", { class: "reading__name" }, "Movement", doingMark), mode, where);

  function showTwin() {
    const t = state.twin;
    if (!t || !t.battery || !t.signal || !t.pose) return; // not a whole state: keep what is shown
    readings.classList.remove("is-waiting");
    const b = t.battery, s = t.signal;
    put(pct, String(Math.round(b.pct)));
    fill.style.width = Math.max(0, Math.min(100, b.pct)) + "%";
    // Green is "fine". The log says "Battery under 20 %" once; the bar says it for as long as it is true.
    bar.dataset.level = b.pct < 10 ? "bad" : b.pct < 20 ? "warn" : "fine";
    put(used, "used " + num(b.used_wh) + " Wh" + (Number.isFinite(b.eta_min) ? " · about " + Math.round(b.eta_min) + " min left" : ""));

    bars.dataset.bars = String(s.bars);
    bars.setAttribute("aria-label", s.bars + " of 4 bars");
    put(dbm, num(s.rssi, 0) + " dBm");
    // The map knows what is in the way, not what is a wall: more than the model counts are said as what they are.
    const counted = s.walls_counted ?? s.walls;
    put(walls, s.walls === 0 ? "no walls crossed"
      : s.walls > counted ? s.walls + " things on the line, counted as " + counted + " walls"
      : s.walls === 1 ? "1 wall crossed" : s.walls + " walls crossed");
    batteryMark.say(b.source);
    signalMark.say(s.source);

    put(mode, MODES[t.mode] || t.mode);
    mode.dataset.mode = t.mode;
    put(where, "at " + place(t.pose.x, t.pose.y) + " m · walked " + num(t.odometer_m) + " m");
  }

  function showWifi() {
    const w = state.wifi;
    wifi.hidden = !w;
    if (!w) return;
    put(wifiText, "Laptop wifi " + num(w.rssi, 0) + " dBm");
    wifiMark.say(w.source);
  }

  // Until the twin has spoken the numbers are dashes, and drawn quietly.
  const readings = h("section", { class: "readings is-waiting", "aria-label": "Cerber" }, battery, signal, doing);
  on("twin", showTwin);
  on("wifi", showWifi);
  showTwin();
  showWifi();
  return readings;
}

// --- Stop, and the time scale ---------------------------------------------------------

export function createControls() {
  const stop = h("button", { class: "stop", type: "button", "aria-keyshortcuts": "Space", onclick: stopNow },
    h("i", { class: "stop__sign" }), h("span", { text: "Stop" }), h("kbd", { text: "Space" }));

  function stopNow() {
    api.stop();
    // The button answers the key as it answers a finger: the operator sees that Space was heard.
    stop.classList.add("is-hit");
    setTimeout(() => stop.classList.remove("is-hit"), 220);
  }

  // Space stops from anywhere on the page, except while the operator types
  // in a field: a name with a space in it must not stop a walk. A focused
  // button would also take Space as a click; here Space means Stop only,
  // and Enter presses buttons.
  document.addEventListener("keydown", (e) => {
    if (!canMove() || e.code !== "Space" || e.ctrlKey || e.metaKey || e.altKey || typing(e.target)) return;
    e.preventDefault();
    if (!e.repeat) stopNow();
  });
  document.addEventListener("keyup", (e) => {
    if (canMove() && e.code === "Space" && !typing(e.target)) e.preventDefault(); // a button clicks when Space comes up
  });

  // How fast simulated time runs: one of four, as a row of radio buttons.
  let wanted = null; // what the operator chose, until the twin says the same
  const choices = SCALES.map((value) => h("button", {
    class: "seg__one", type: "button", role: "radio", "aria-label": value + " times", text: value + "×",
    onclick: () => choose(value),
  }));
  const scale = h("div", { class: "seg", role: "radiogroup", "aria-label": "Time scale" }, ...choices);

  let forget = 0;
  function choose(value) {
    wanted = value;
    api.setScale(value);
    showScale();
    // A twin that is offline never answers: then the row goes back to what is true.
    clearTimeout(forget);
    forget = setTimeout(() => { wanted = null; showScale(); }, 1500);
  }
  function showScale() {
    const said = state.twin ? state.twin.scale : 1;
    if (wanted === said) wanted = null;
    const now = wanted ?? said;
    choices.forEach((one, i) => {
      const chosen = SCALES[i] === now;
      one.setAttribute("aria-checked", String(chosen));
      one.tabIndex = chosen ? 0 : -1;
    });
  }
  // Left and right walk the row, as in any radio group.
  scale.addEventListener("keydown", (e) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const at = choices.indexOf(document.activeElement);
    const next = SCALES[(at + step + SCALES.length) % SCALES.length];
    choose(next);
    choices[SCALES.indexOf(next)].focus();
  });
  on("twin", showScale);
  showScale();

  return h("div", { class: "controls" }, stop, scale);
}
