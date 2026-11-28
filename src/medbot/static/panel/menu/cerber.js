// The top of the menu: who Cerber is talking to, how full its battery is,
// how good its signal, what it does and where, and the two controls: Stop
// and how fast simulated time runs.
//
// Every number the twin makes up carries the word "simulated"; the laptop's
// own wifi, read from macOS, says "measured" (CONTRACTS.md §6).

import { state, on } from "../state.js";
import * as api from "../api.js";
import { h, put, typing } from "./dom.js";
import { num, place, MODES } from "./words.js";

const SCALES = [1, 2, 4, 8];

const mark = (word) => h("span", { class: "mark" + (word === "measured" ? " mark--real" : ""), text: word });

// --- the header: one name, one quiet line -------------------------------------------

export function createHeader() {
  const lamp = h("i", { class: "lamp" });
  const line = h("span");
  // The way back to the drive page: Cerber's camera and the keys. The panel itself never drives.
  const away = h("a", { class: "link head__away", href: "/", text: "Drive page", title: "Cerber's camera and the keys" });
  const head = h("header", { class: "head" },
    h("h1", { text: "Cerber" }),
    away,
    h("p", { class: "head__status" }, lamp, line));

  function show() {
    lamp.classList.toggle("is-on", state.online);
    put(line, (state.online ? "Online" : "Offline") + " · " + (state.map ? state.map.name : "no map"));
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
  const battery = h("div", { class: "reading battery" },
    h("p", { class: "reading__name" }, "Battery", mark("simulated")),
    h("p", { class: "battery__value" }, pct, h("span", { class: "battery__unit", text: "%" })),
    bar, used);

  // Signal: four bars, the dBm, the walls between Cerber and the access point.
  const bars = h("span", { class: "bars", role: "img" }, h("i"), h("i"), h("i"), h("i"));
  const dbm = h("span", { class: "signal__dbm", text: "–" });
  const walls = h("p", { class: "reading__more", text: " " });
  const wifi = h("p", { class: "reading__more wifi", hidden: true });
  const wifiText = h("span");
  wifi.append(wifiText, mark("measured"));
  const signal = h("div", { class: "reading signal" },
    h("p", { class: "reading__name" }, "Signal", mark("simulated")),
    h("p", { class: "signal__value" }, bars, dbm),
    walls, wifi);

  // State: what it does, in a word; where it is; how far it has walked.
  const mode = h("p", { class: "mode", text: "Waiting for Cerber" });
  const where = h("p", { class: "reading__more", text: " " });
  const doing = h("div", { class: "reading doing" }, mode, where);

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
    put(walls, s.walls === 0 ? "no walls crossed" : s.walls === 1 ? "1 wall crossed" : s.walls + " walls crossed");

    put(mode, MODES[t.mode] || t.mode);
    mode.dataset.mode = t.mode;
    put(where, "at " + place(t.pose.x, t.pose.y) + " m · walked " + num(t.odometer_m) + " m");
  }

  function showWifi() {
    const w = state.wifi;
    wifi.hidden = !w;
    if (w) put(wifiText, "Laptop wifi " + num(w.rssi, 0) + " dBm");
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
    if (e.code !== "Space" || e.ctrlKey || e.metaKey || e.altKey || typing(e.target)) return;
    e.preventDefault();
    if (!e.repeat) stopNow();
  });
  document.addEventListener("keyup", (e) => {
    if (e.code === "Space" && !typing(e.target)) e.preventDefault(); // a button clicks when Space comes up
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
