// The top of the menu: whether the simulation runs, how full the simulated
// battery is, how good the simulated signal, what the simulated Cerber does
// and where, and the two controls: Stop and how fast simulated time runs.
//
// Every number the twin makes up carries the word "simulated"; the laptop's
// own wifi, read from macOS, says "measured" (CONTRACTS.md §6). The word
// comes from the number's own "source", so a made-up one (the mock's wifi)
// can never read as measured.
//
// With the real robot's odometry (medbot --robot-odom, state.odom) the state
// block is the real robot's: where it stands, how far it walked, "measured";
// "The robot is here" and "From the phone" place it on the map. Stop and the
// time scale are the twin's, so they are off then: the panel never drives.

import { state, on, isReal } from "../state.js";
import { inWords } from "../areas.js";
import * as api from "../api.js";
import { h, put, typing } from "./dom.js";
import { num, place, MODES } from "./words.js";
import { odomWords } from "../odom.js";
import { watchLinks } from "./links.js";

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
  // Home is the fleet workspace when sign-in is enabled and the drive page otherwise.
  const away = h("span", { class: "head__away head__links" },
    h("a", { class: "link", href: "/", text: "MedBot home" }),
    " · ",
    h("a", { class: "link", href: "/hub", text: "Hub", title: "Capability hub & plugins" }));
  const drive = h("a", { class: "link", href: "/console", text: "Open drive console", hidden: true });
  watchLinks((links, old) => { drive.hidden = old || !links?.drive_console; });
  const head = h("header", { class: "head" },
    h("h1", { text: "Cerber" }),
    away,
    h("p", { class: "head__status" }, lamp, line), drive);

  // The lamp is this page's socket to the simulation, and says only that. Whether the real Cerber is
  // switched on, where it is and how its link is, nothing here knows.
  const status = head.querySelector(".head__status");
  status.title = "The simulation in medbot answers this page. Nothing here knows where the real Cerber is.";

  function show() {
    lamp.classList.toggle("is-on", state.online);
    put(line, (state.online ? "Simulation running" : "Simulation not connected") + " · " + (state.map ? state.map.display_name || state.map.name : "no map"));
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
  // Two short lines, never one long one that leaves a word alone: what is left first, then what was used.
  const used = h("p", { class: "reading__more battery__more", text: " " });
  const batteryMark = mark(), signalMark = mark(), wifiMark = mark(), doingMark = mark();
  const battery = h("div", { class: "reading battery" },
    h("p", { class: "reading__name" }, "Battery", batteryMark),
    h("p", { class: "battery__value" }, pct, h("span", { class: "battery__unit", text: "%" })),
    bar, used);

  // Signal: four bars, the dBm, the walls between Cerber and the access point.
  const bars = h("span", { class: "bars", role: "img" }, h("i"), h("i"), h("i"), h("i"));
  const dbm = h("span", { class: "signal__dbm", text: "–" });
  const dbmUnit = h("span", { class: "signal__unit", text: "dBm" });
  const walls = h("p", { class: "reading__more", text: " " });
  const wifi = h("p", { class: "reading__more wifi", hidden: true });
  const wifiText = h("span");
  wifi.title = "This laptop's own wifi, read from macOS";
  wifi.append(wifiText, wifiMark);
  const signal = h("div", { class: "reading signal" },
    h("p", { class: "reading__name" }, "Signal", signalMark),
    h("p", { class: "signal__value" }, bars, h("span", {}, dbm, dbmUnit)),
    walls, wifi);

  // Movement: what the twin does, in a word; where it is; how far it has walked. All of it is the
  // simulation's, and marked so as the battery and the signal are: "Walking" must not read as Cerber walking.
  // With the real robot (state.odom) the block is the real robot's: "Real robot", "measured", why, and the placing.
  const mode = h("p", { class: "mode", text: "Waiting for the simulation" });
  const where = h("p", { class: "reading__more", text: " " });
  const simName = h("p", { class: "reading__name" }, "Movement", doingMark);
  const realName = h("p", { class: "reading__name", hidden: true }, "Real robot", mark("measured"));
  const why = h("p", { class: "reading__more odom__why", hidden: true });
  const here = h("button", { class: "button", type: "button", onclick: hereClick });
  const fromPhone = h("button", { class: "button", type: "button", text: "From the phone", title: "Take the phone's place on the map: the phone fixed on the robot", onclick: () => api.placeRobotFromPhone() });
  const placing = h("div", { class: "odom__place", hidden: true }, here, fromPhone);
  const doing = h("div", { class: "reading doing" }, simName, realName, mode, where, why, placing);

  function hereClick() {
    if (state.placing) return api.setPlacing(null);
    api.setPlacing({ at: null });
  }

  // 7 times a second while medbot reads the robot's odometry; not at all without it.
  function showOdom() {
    const o = state.odom, real = isReal();
    realName.hidden = !real;
    simName.hidden = real;
    why.hidden = placing.hidden = !real;
    if (!real) return;
    if (!o) {
      // Real walks without the odometry: the robot is where the phone on it says.
      const w = state.walk, p = w.pose;
      put(mode, p ? "Placed by the phone" : "No position");
      mode.dataset.mode = p ? "odom-live" : "odom-wait";
      put(where, p ? "at " + place(p.x, p.y) + " m" + inWords(p.x, p.y) + " · heading " + Math.round((((p.heading * 180) / Math.PI) % 360 + 360) % 360) + "°" : " ");
      put(why, p ? "From the phone on the robot. No odometry to check it against (--robot-odom)." : "The phone: " + (w.pose_why || "no pose") + ".");
      placing.hidden = true;
      return;
    }
    const w = odomWords(o, performance.now());
    put(mode, w.mode);
    mode.dataset.mode = "odom-" + w.kind;
    put(where, w.where || " ");
    const p = state.placing;
    put(why, p ? (p.at ? "Now click toward where the robot faces." : "Click the robot's place on the map. Esc cancels.") : w.why);
    why.classList.toggle("is-ask", !!p);
    placing.hidden = !(w.place || p);
    put(here, p ? "Cancel" : o.pose ? "Place again" : "The robot is here");
    here.classList.toggle("button--go", !p && !o.pose);
    fromPhone.hidden = !!p || !o.phone;
  }

  function showTwin() {
    const t = state.twin;
    if (!t || !t.battery || !t.signal || !t.pose) return; // not a whole state: keep what is shown
    readings.classList.remove("is-waiting");
    const b = t.battery, s = t.signal;
    put(pct, String(Math.round(b.pct)));
    fill.style.width = Math.max(0, Math.min(100, b.pct)) + "%";
    // Green is "fine". The log says "Battery under 20 %" once; the bar says it for as long as it is true.
    bar.dataset.level = b.pct < 10 ? "bad" : b.pct < 20 ? "warn" : "fine";
    put(used, (Number.isFinite(b.eta_min) ? "about " + Math.round(b.eta_min) + " min left\n" : "") + "used " + num(b.used_wh) + " Wh");

    bars.dataset.bars = String(s.bars);
    bars.setAttribute("aria-label", s.bars + " of 4 bars");
    put(dbm, num(s.rssi, 0));
    // The map knows what is in the way, not what is a wall: more than the model counts are said as what they are.
    const counted = s.walls_counted ?? s.walls;
    put(walls, s.walls === 0 ? "no walls crossed"
      : s.walls > counted ? s.walls + " things on the line, counted as " + counted + " walls"
      : s.walls === 1 ? "1 wall crossed" : s.walls + " walls crossed");
    batteryMark.say(b.source);
    signalMark.say(s.source);

    if (isReal()) return; // the state block is the real robot's
    put(mode, MODES[t.mode] || t.mode);
    mode.dataset.mode = t.mode;
    put(where, "at " + place(t.pose.x, t.pose.y) + " m" + inWords(t.pose.x, t.pose.y) + " · walked " + num(t.odometer_m) + " m");
  }

  function showWifi() {
    const w = state.wifi;
    wifi.hidden = !w;
    if (!w) return;
    put(wifiText, "Laptop " + num(w.rssi, 0) + " dBm");
    wifiMark.say(w.source);
  }

  // Until the twin has spoken the numbers are dashes, and drawn quietly.
  const readings = h("section", { class: "readings is-waiting", "aria-label": "Cerber" }, battery, signal, doing);
  on("twin", showTwin);
  on("wifi", showWifi);
  on("odom", showOdom);
  on("placing", showOdom);
  on("walk", showOdom);
  showTwin();
  showWifi();
  showOdom();
  return readings;
}

// --- Stop, and the time scale ---------------------------------------------------------

export function createControls() {
  const stop = h("button", { class: "stop", type: "button", "aria-keyshortcuts": "Space", onclick: stopNow },
    h("i", { class: "stop__sign" }), h("span", { text: "Stop" }), h("kbd", { text: "Space" }));

  function stopNow() {
    // Every stop each time: the twin's, the real walk's, and POST /api/walk/stop, which always sends the
    // real robot a stop. Never only one picked by isReal(): with --fleet state.walk can be empty while a
    // real walk runs (another tab started it), and the stop would go to the twin alone.
    api.stopAll();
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

  // With the real robot on the map, the time scale would speed up a twin that is not shown: it is off.
  // Stop is never off: Stop and Space stop the twin and a real walk and send the robot a stop (api.stopAll).
  const why = h("p", { class: "controls__why", hidden: true });
  let shown = null;
  function showReal() {
    const real = isReal(), walks = real && !!(state.walk && state.walk.allowed), key = real + "|" + walks;
    if (key === shown) return;
    shown = key;
    stop.title = "Stops the twin and a real walk, and sends the robot a stop (also Space)";
    choices.forEach((one) => { one.disabled = real; });
    scale.setAttribute("aria-disabled", String(real));
    why.hidden = !real;
    put(why, walks ? "Stop and Space stop a real walk and send the robot a stop. The time scale belongs to the simulation."
      : "Stop and Space also send the robot a stop. The time scale belongs to the simulation. Real walks are off: start medbot with --allow-walk. The Drive page walks the robot.");
  }
  on("odom", showReal);
  on("walk", showReal);
  showReal();

  return h("div", { class: "controls" }, stop, scale, why);
}
