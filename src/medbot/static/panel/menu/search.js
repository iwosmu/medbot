// The simulated search mission (docs/search.md, src/medbot/twin/search.py): one card, two starts.
//
//   Search this room       the simulated Cerber walks to the viewpoints that see the floor of the map,
//                          looks round at each (a sweep of what is known)
//   Explore the building   it starts from nothing known, walks to the edge of what its simulated LiDAR
//                          has seen, and looks round there (src/medbot/twin/explore.py, issue #30)
//
// Either one sees the same simulated people (the space's hidden ones and the Person (simulation) tags)
// with the same camera model, and a find goes the same way: it turns to the person, holds the find until
// the simulated signal is good, and reports a simulated Injured person with its error radius. Starting
// one ends the other. Stop and Space end either (cerber.js), and so does a click on the floor. Shown only
// with the simulation (not isReal()).

import { state, on, isReal } from "../state.js";
import * as api from "../api.js";
import { h, put } from "./dom.js";
import { searchWords, searchRowState } from "./words.js";

// One row of the Mission section (also lead.js, walk.js): the action's button at the left, its state at the right;
// under it, what it says while it runs, and its options behind one small "Options", closed at the start.
export function taskRow(button, state, ...under) {
  return h("div", { class: "task" }, h("div", { class: "task__row" }, button, state), ...under);
}
export function options(label, ...kids) {
  return h("details", { class: "task__opts" }, h("summary", { text: "Options", "aria-label": label }), h("div", { class: "task__optsbody" }, ...kids));
}

export function createSearch() {
  const line = h("p", { class: "task__line search__line", text: " " });
  const find = h("p", { class: "task__line search__find", hidden: true });
  const report = h("p", { class: "task__line search__report", hidden: true });
  const fill = h("i");
  const bar = h("div", { class: "bar search__bar", role: "progressbar", "aria-label": "How far the mission is", hidden: true }, fill);

  // Explore the building's two choices: how it picks the next frontier, and how much simulated time it has.
  const strategy = h("select", { class: "sim-select", "aria-label": "How the exploration picks where to go" },
    h("option", { value: "gain", text: "Most new floor a second first" }),
    h("option", { value: "nearest", text: "Nearest first" }));
  const budget = h("select", { class: "sim-select", "aria-label": "When to finish exploring" },
    h("option", { value: "coverage", text: "Reachable floor is searched", selected: true }),
    h("option", { value: "300", text: "5 min" }),
    h("option", { value: "600", text: "10 min" }),
    h("option", { value: "1200", text: "20 min" }));

  // The help is the buttons' title: the rows say what they do in their names.
  const room = h("button", { class: "button task__go", type: "button", text: "Search this room",
    title: "The simulated Cerber walks to the map's viewpoints and looks round at each. A find is reported where the signal is good.",
    onclick: () => api.search({ area: "room" }) });
  const building = h("button", { class: "button task__go", type: "button", text: "Explore the building",
    title: "The simulated Cerber starts from nothing known, follows open passages and checks the floor by camera. A find is reported where the signal is good.",
    onclick: () => api.search({ area: "building", strategy: strategy.value,
      budget_s: budget.value === "coverage" ? "coverage" : Number(budget.value) }) });
  const roomState = h("span", { class: "task__state", text: "Ready" });
  const buildingState = h("span", { class: "task__state", text: "Ready" });
  const stop = h("button", { class: "button", type: "button", text: "Stop", hidden: true, onclick: () => api.stop() });
  const download = h("a", { class: "link", href: "/api/twin/search", download: "simulated-search.json", text: "Report JSON", hidden: true });
  const choices = h("div", { class: "sim-row", role: "group", "aria-label": "Explore the building" },
    h("label", { class: "sim-pick" }, h("span", { text: "Explore order" }), strategy),
    h("label", { class: "sim-pick" }, h("span", { text: "Until" }), budget));

  // The exploration's map in the scene (scene/explore.js): what each colour is.
  const legend = h("p", { class: "sim-legend", hidden: true },
    h("span", { class: "sim-dot sim-dot--unknown" }), "Not seen ",
    h("span", { class: "sim-dot sim-dot--seen" }), "LiDAR ",
    h("span", { class: "sim-dot sim-dot--searched" }), "Camera ",
    h("span", { class: "sim-dot sim-dot--frontier" }), "Frontier");

  // What the running (or last) mission says: under the row of the one it is.
  const more = h("div", { class: "task__more", hidden: true }, line, find, report, bar, legend,
    h("div", { class: "task__buttons" }, stop, download));
  const roomRow = taskRow(room, roomState);
  const buildingRow = taskRow(building, buildingState, options("Options of Explore the building", choices));
  const block = h("div", { class: "search", role: "group", "aria-label": "Simulated search" }, roomRow, buildingRow);

  let shown = "";
  function show() {
    block.hidden = isReal() || !state.map;
    if (block.hidden) return;
    const s = state.twin ? state.twin.search : null, w = searchWords(s);
    const key = JSON.stringify([w, s ? s.area : null]) + state.online;
    if (key === shown) return; // the state comes 10 times a second
    shown = key;
    const area = s ? s.area : null;
    put(roomState, searchRowState(w, area, "room"));
    put(buildingState, searchRowState(w, area, "building"));
    for (const [one, it] of [[roomState, "room"], [buildingState, "building"]]) one.dataset.kind = area === it ? w.kind : "idle";
    // Under the row of the mission that runs or ran; nothing under either while all is ready.
    more.hidden = !s;
    if (s) (area === "building" ? buildingRow : roomRow).insertBefore(more, area === "building" ? buildingRow.querySelector(".task__opts") : null);
    put(line, s ? w.line : " ");
    line.hidden = !s || !w.line;
    find.hidden = !w.find;
    put(find, w.find || " ");
    report.hidden = !w.report;
    put(report, w.report || " ");
    bar.hidden = w.progress === null;
    if (w.progress !== null) {
      bar.setAttribute("aria-label", area === "building" ? "Reachable floor searched by camera" : "Search viewpoints visited");
      fill.style.width = Math.round(100 * w.progress) + "%";
      bar.setAttribute("aria-valuenow", String(Math.round(100 * w.progress)));
    }
    // While one runs the two starts stay where they are, off: nothing moves under the operator's pointer.
    room.disabled = building.disabled = !state.online || !w.start;
    put(room, area === "room" && w.start ? "Search this room again" : "Search this room");
    put(building, area === "building" && w.start ? "Explore again" : "Explore the building");
    stop.hidden = w.start;
    download.hidden = !s;
    legend.hidden = area !== "building";
  }
  on("twin", show);
  on("map", show);
  on("online", show);
  on("odom", show);
  on("walk", show);
  show();
  return block;
}
