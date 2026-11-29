// The mission log: `state.events` as short sentences, newest first, and a
// link to take the whole log away as a file.

import { state, on } from "../state.js";
import { h } from "./dom.js";
import { createTeller } from "./words.js";

const FIRST = 40; // lines shown until the operator asks for all: a long mission has thousands

export function createLog() {
  const list = h("ol", { class: "log" });
  const empty = h("p", { class: "empty", text: "Nothing has happened yet." });
  const more = h("button", { class: "link", type: "button", hidden: true, onclick: () => { whole = true; draw(); } });
  const count = h("span", { class: "sec__count" });
  const exportLink = h("a", { class: "link", href: "/api/events/export", download: "", text: "Export" });

  // In mock mode the server's log is not this page's: the file is made here, from what the page has.
  if (new URLSearchParams(location.search).has("mock")) {
    exportLink.addEventListener("click", (e) => {
      e.preventDefault();
      const file = URL.createObjectURL(new Blob([JSON.stringify({ events: state.events }, null, 2)], { type: "application/json" }));
      h("a", { href: file, download: "mission-log.json" }).click();
      setTimeout(() => URL.revokeObjectURL(file), 1000);
    });
  }

  // A type's label for the sentences, read when the sentence is made: the types may load after the log.
  const labelOf = (type) => (state.types.find((t) => t.type === type) || {}).label;
  let tell = createTeller(labelOf);
  let lines = [];    // one for each event read so far, oldest first
  let whole = false; // all lines, not only the newest

  const line = (l) => h("li", { class: l.warn ? "is-warn" : null }, h("time", { text: l.time }), h("span", { text: l.text }));

  function draw() {
    const shown = whole ? lines : lines.slice(-FIRST);
    list.replaceChildren(...shown.map(line).reverse());
    showRest();
  }
  function showRest() {
    empty.hidden = lines.length > 0;
    list.hidden = !lines.length;
    more.hidden = whole || lines.length <= FIRST;
    more.textContent = "Show all " + lines.length;
    count.textContent = lines.length ? String(lines.length) : "";
  }

  function read() {
    const events = state.events;
    // The log only grows. If it is ever shorter than what was read, start again.
    if (events.length < lines.length) { tell = createTeller(labelOf); lines = []; list.replaceChildren(); }
    const fresh = events.slice(lines.length).map(tell);
    if (!fresh.length) return showRest();
    lines = lines.concat(fresh);
    for (const l of fresh) list.prepend(line(l));
    while (!whole && list.children.length > FIRST) list.lastChild.remove();
    showRest();
  }
  on("events", read);
  read();

  return h("section", { class: "sec" },
    h("div", { class: "sec__head" }, h("h2", { text: "Mission log" }), count, exportLink),
    list, empty, more);
}
