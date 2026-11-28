// The left side: a stub until the menu package (T4) is here. Plain lists of
// what is in `state`, so that mock mode can be seen to work: the twin's
// numbers, a row of chips to drag onto the floor, the incidents, the layers
// and the mission log. No design yet: that is the menu package's work.
//
// What the real menu must keep (docs/panel/CONTRACTS.md §6): it builds
// itself from `state`, sends `tag-drag` and `fly-to`, and calls the api.
// It also answers `tag-drop`: the scene says where the chip fell, the menu
// makes the incident.

import { state, on, emit } from "../state.js";
import * as api from "../api.js";

export function createMenu(root) {
  const el = (tag, props = {}, ...kids) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...kids);
    return node;
  };
  const part = (title) => {
    const body = el("div");
    root.append(el("section", {}, el("h2", { textContent: title }), body));
    return body;
  };

  root.append(el("h1", { textContent: "Cerber · panel" }), el("p", { textContent: "A stub menu. Everything the twin shows is simulated." }));
  const said = el("p", { role: "status" });
  root.append(said);
  on("say", ({ text }) => { said.textContent = text; });
  on("rejected", (m) => { said.textContent = "The twin cannot go there: " + m.reason + "."; });
  on("stopped", (m) => { said.textContent = "The twin stopped: " + m.reason + "."; });

  // --- the twin's numbers -------------------------------------------------------
  const twin = part("Twin");
  const facts = el("pre");
  facts.style.whiteSpace = "pre-wrap"; // a long line folds: the menu is narrow
  const stop = el("button", { textContent: "Stop", onclick: () => api.stop() });
  const scale = el("select", { onchange: () => api.setScale(+scale.value) }, ...[1, 2, 4, 8].map((v) => el("option", { value: v, textContent: v + "× time" })));
  twin.append(facts, stop, " ", scale);
  function showFacts() {
    const t = state.twin, w = state.wifi;
    facts.textContent = [
      "link     " + (state.online ? "online" : "offline"),
      "map      " + (state.map ? state.map.name + ", " + state.map.width + " × " + state.map.height + " cells" : "no map"),
      "cloud    " + (state.cloud ? state.cloud.count + " points" : "none"),
      "mode     " + (t ? t.mode : "–"),
      "pose     " + (t ? t.pose.x.toFixed(2) + ", " + t.pose.y.toFixed(2) + " m, " + t.pose.yaw.toFixed(2) + " rad" : "–"),
      "walked   " + (t ? t.odometer_m.toFixed(1) + " m" : "–"),
      "battery  " + (t ? t.battery.pct + " %, " + t.battery.watts + " W, " + t.battery.eta_min + " min left (simulated)" : "–"),
      "signal   " + (t ? t.signal.rssi + " dBm, " + t.signal.bars + " bars, " + t.signal.walls + " walls (simulated)" : "–"),
      "wifi     " + (w ? w.rssi + " dBm (" + w.source + ")" : "–"),
      "path     " + (state.path ? state.path.length_m + " m, " + state.path.eta_s + " s" + (state.path.snapped ? ", snapped" : "") : "–"),
    ].join("\n");
  }
  for (const name of ["online", "map", "cloud", "twin", "wifi", "path"]) on(name, showFacts);
  showFacts();

  // --- the chips: drag one onto the floor ---------------------------------------
  const chips = part("Tags: drag one onto the floor");
  on("types", () => {
    chips.replaceChildren(...state.types.map(({ type, label }) => {
      const chip = el("button", { className: "chip chip--" + type, textContent: label });
      chip.dataset.type = type;
      chip.style.touchAction = "none"; // a finger's drag is the chip's, not the page's
      chip.addEventListener("pointerdown", (down) => {
        if (down.button !== 0) return;
        down.preventDefault();
        chip.setPointerCapture(down.pointerId); // the chip keeps hearing the pointer over the scene
        const send = (phase, e) => emit("tag-drag", { type, clientX: e.clientX, clientY: e.clientY, phase });
        const drag = new AbortController();
        const end = (phase) => (e) => { drag.abort(); send(phase, e); };
        chip.addEventListener("pointermove", (e) => send("move", e), { signal: drag.signal });
        chip.addEventListener("pointerup", end("end"), { signal: drag.signal });
        chip.addEventListener("pointercancel", end("cancel"), { signal: drag.signal });
        send("start", down);
      });
      return chip;
    }));
  });
  on("tag-drop", ({ type, x, y }) => api.createIncident({ type, x, y }));

  // --- the incidents --------------------------------------------------------------
  const incidents = el("ul");
  part("Incidents").append(incidents);
  function showIncidents() {
    incidents.replaceChildren(...state.incidents.map((i) => el("li", {},
      el("button", { textContent: (i.id === state.selected ? "● " : "") + i.name, onclick: () => { api.select(i.id); emit("fly-to", { x: i.x, y: i.y }); } }),
      " " + i.status + ", " + i.x.toFixed(2) + ", " + i.y.toFixed(2) + " ",
      el("button", { textContent: "Remove", onclick: () => api.deleteIncident(i.id) }),
    )));
  }
  on("incidents", showIncidents);
  on("selected", showIncidents);

  // --- the layers -------------------------------------------------------------------
  const layers = part("Layers");
  function showLayers() {
    layers.replaceChildren(...Object.entries(state.layers).map(([name, shown]) =>
      el("label", {}, el("input", { type: "checkbox", checked: shown, onchange: (e) => api.setLayer(name, e.target.checked) }), " " + name + " ")));
  }
  on("layers", showLayers);
  showLayers();

  // --- the mission log ----------------------------------------------------------------
  const log = el("ol");
  part("Mission log").append(log);
  on("events", () => {
    log.replaceChildren(...state.events.slice(-8).map((e) => el("li", { value: e.seq, textContent: e.ts.slice(11, 19) + "  " + e.kind })));
  });
}
