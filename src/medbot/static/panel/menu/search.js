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
import { searchWords } from "./words.js";

export function createSearch() {
  const title = h("p", { class: "mode", text: "Ready" });
  const line = h("p", { class: "reading__more search__line", text: " " });
  const find = h("p", { class: "reading__more search__find", hidden: true });
  const report = h("p", { class: "reading__more search__report", hidden: true });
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

  const room = h("button", { class: "button button--go", type: "button", text: "Search this room", onclick: () => api.search({ area: "room" }) });
  const building = h("button", { class: "button button--go", type: "button", text: "Explore the building",
    onclick: () => api.search({ area: "building", strategy: strategy.value,
      budget_s: budget.value === "coverage" ? "coverage" : Number(budget.value) }) });
  const stop = h("button", { class: "button", type: "button", text: "Stop", hidden: true, onclick: () => api.stop() });
  const download = h("a", { class: "link", href: "/api/twin/search", download: "simulated-search.json", text: "Report JSON", hidden: true });
  // Each choice with its name beside it: two bare lists under a card with two buttons said nothing about whose they are.
  const choices = h("div", { class: "sim-row", role: "group", "aria-label": "Explore the building" },
    h("label", { class: "sim-pick" }, h("span", { text: "Explore" }), strategy),
    h("label", { class: "sim-pick" }, h("span", { text: "Until" }), budget));
  const actions = h("div", { class: "sim-actions" }, room, building, stop, download);

  // The exploration's map in the scene (scene/explore.js): what each colour is.
  const legend = h("p", { class: "sim-legend", hidden: true },
    h("span", { class: "sim-dot sim-dot--unknown" }), "Not seen ",
    h("span", { class: "sim-dot sim-dot--seen" }), "LiDAR ",
    h("span", { class: "sim-dot sim-dot--searched" }), "Camera ",
    h("span", { class: "sim-dot sim-dot--frontier" }), "Frontier");

  const block = h("section", { class: "readings search sim-card", "aria-label": "Simulated search" },
    h("div", { class: "reading" },
      h("p", { class: "reading__name" }, "Search", h("span", { class: "mark", text: "simulated" })),
      title, line, find, report, bar, choices, actions, legend));

  let shown = "";
  function show() {
    block.hidden = isReal() || !state.map;
    if (block.hidden) return;
    const s = state.twin ? state.twin.search : null, w = searchWords(s);
    const key = JSON.stringify([w, s ? s.area : null]) + state.online;
    if (key === shown) return; // the state comes 10 times a second
    shown = key;
    put(title, w.title);
    title.dataset.mode = "search-" + w.kind;
    put(line, w.line);
    find.hidden = !w.find;
    put(find, w.find || " ");
    report.hidden = !w.report;
    put(report, w.report || " ");
    bar.hidden = w.progress === null;
    if (w.progress !== null) {
      bar.setAttribute("aria-label", s.area === "building" ? "Reachable floor searched by camera" : "Search viewpoints visited");
      fill.style.width = Math.round(100 * w.progress) + "%";
      bar.setAttribute("aria-valuenow", String(Math.round(100 * w.progress)));
    }
    choices.hidden = !w.start;
    room.hidden = building.hidden = !w.start;
    room.disabled = building.disabled = !state.online;
    put(room, s && s.area === "room" && w.start ? "Search this room again" : "Search this room");
    put(building, s && s.area === "building" && w.start ? "Explore again" : "Explore the building");
    stop.hidden = w.start;
    download.hidden = !s;
    legend.hidden = !(s && s.area === "building");
  }
  on("twin", show);
  on("map", show);
  on("online", show);
  on("odom", show);
  on("walk", show);
  show();
  return block;
}
