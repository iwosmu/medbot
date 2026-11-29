// One way to open and close a section of the menu (Incidents, Places, Rooms, Layers, Links, Recovery, the fire
// drill, the log): one header style, the name at the left, a count or a state at the right, a chevron.
//
//   fold(section, { key: "places", open: false })
//
// The section is built by its own module with a ".sec__head" (an h2 and, beside it, a count or a link). fold()
// turns that head into one button: the count and the words go to its right side, a link or a button (Export,
// Add place) goes to the top of the body, since a button may not sit inside a button. The rest of the section
// is the body. The open or closed state the operator chose is kept in localStorage ("medbot.menu.open.<key>").
//
//   askOpen(section)   the module asks for its section to open because the operator is needed there (a new
//                      incident, a lost link, a room selected). It is not saved: the operator's own choice is.

import { h } from "./dom.js";

const KEY = "medbot.menu.open.";

export function storedOpen(key) {
  try {
    const value = localStorage.getItem(KEY + key);
    return value === null ? null : value === "1";
  } catch { return null; }
}

function store(key, open) {
  try { localStorage.setItem(KEY + key, open ? "1" : "0"); } catch { /* private mode: not kept */ }
}

export function askOpen(section) {
  if (section) section.dispatchEvent(new CustomEvent("fold-open"));
}

export function fold(section, { key, open = false }) {
  const head = section.querySelector(":scope > .sec__head");
  const title = head ? head.querySelector("h2") : null;
  const name = title ? title.textContent : key;
  const aside = h("span", { class: "fold__aside" });
  const tools = h("div", { class: "fold__tools" });
  if (head) {
    for (const kid of [...head.children]) {
      if (kid === title) continue;
      if (kid.matches("button, a, input, select") || kid.querySelector("button, a, input, select")) tools.append(kid);
      else aside.append(kid);
    }
  }
  const id = "fold-" + key;
  const toggle = h("button", { class: "fold__toggle", type: "button", "aria-expanded": "false", "aria-controls": id },
    h("span", { class: "fold__name", text: name }), aside, h("i", { class: "fold__chev", "aria-hidden": "true" }));
  const body = h("div", { class: "fold__body", id });
  if (tools.children.length) body.append(tools);
  body.append(...[...section.childNodes].filter((node) => node !== head));
  section.replaceChildren(h("h2", { class: "fold__head" }, toggle), body);
  section.classList.add("fold");
  section.dataset.fold = key;

  let isOpen = false;
  function set(next, save) {
    isOpen = !!next;
    toggle.setAttribute("aria-expanded", String(isOpen));
    body.hidden = !isOpen;
    section.classList.toggle("is-open", isOpen);
    if (save) store(key, isOpen);
  }
  toggle.addEventListener("click", () => set(!isOpen, true));
  section.addEventListener("fold-open", () => { if (!isOpen) set(true, false); });
  set(storedOpen(key) ?? open, false);
  return section;
}
