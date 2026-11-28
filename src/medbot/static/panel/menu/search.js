// Search this room (docs/search.md, src/medbot/twin/search.py): the simulated
// Cerber walks to the viewpoints that see the floor, looks round at each,
// and when the simulated camera sees a person it goes back to where the
// simulated signal is good and reports an Injured person with its error
// radius. Shown only with the simulation (not isReal()). Stop and Space end it
// (cerber.js): Stop stops the twin, and the twin ends its search.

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
  const bar = h("div", { class: "bar search__bar", role: "progressbar", "aria-label": "Viewpoints visited", hidden: true }, fill);
  const go = h("button", { class: "button button--go", type: "button", text: "Search this room", onclick: () => api.search() });
  const buttons = h("div", { class: "odom__place" }, go);
  const block = h("section", { class: "readings search", "aria-label": "Search this room" },
    h("div", { class: "reading" }, h("p", { class: "reading__name" }, "Search", h("span", { class: "mark", text: "simulated" })), title, line, find, report, bar, buttons));

  let shown = "";
  function show() {
    block.hidden = isReal() || !state.map;
    if (block.hidden) return;
    const t = state.twin, w = searchWords(t ? t.search : null);
    const key = JSON.stringify(w) + state.online;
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
      fill.style.width = Math.round(100 * w.progress) + "%";
      bar.setAttribute("aria-valuenow", String(Math.round(100 * w.progress)));
    }
    buttons.hidden = !w.button;
    put(go, w.button || "Search this room");
    go.disabled = !state.online;
  }
  on("twin", show);
  on("map", show);
  on("online", show);
  on("odom", show);
  on("walk", show);
  show();
  return block;
}
