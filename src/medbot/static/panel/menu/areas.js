// The rooms and zones of the floor (src/medbot/areas.py, docs/places.md), read only: "Rooms (N)", closed at the
// start, with a search box and the list; a click on a room (here or its label on the map) opens its card: the name,
// the code, the kind, where it comes from, its note, its facts as a small table, and the places in it.
//
// Every name, code, note and fact comes from a file: it goes in as text (textContent), never as HTML.

import { state, on, emit } from "../state.js";
import { selectArea, inside, SOURCE } from "../areas.js";
import { selectPlace, labelOf, groupOf } from "../places.js";
import { sign } from "../../places-icons.js";
import { h, put } from "./dom.js";

const fold = (s) => String(s || "").toLocaleLowerCase("en").normalize("NFKD").replace(/[\u0300-\u036f]/g, "");

export function createRooms() {
  let open = false;
  const count = h("span", { class: "rooms__count" });
  const toggle = h("button", { class: "rooms__toggle", type: "button", "aria-expanded": "false", onclick: () => setOpen(!open) },
    h("span", { class: "rooms__chevron", "aria-hidden": "true" }), h("h2", { text: "Rooms" }), count);
  const find = h("input", { class: "rooms__find", type: "search", placeholder: "Find a room, a code or a kind", "aria-label": "Find a room",
    autocomplete: "off", spellcheck: "false", oninput: () => showList(), onkeydown: (e) => { if (e.key === "Escape") { find.value = ""; showList(); } } });
  const list = h("ul", { class: "rooms__list" });
  const none = h("p", { class: "empty", hidden: true });
  const from = h("p", { class: "rooms__from" });
  const body = h("div", { class: "rooms__body", hidden: true }, find, list, none, from);
  const card = h("div", { class: "room-card", hidden: true });
  const section = h("section", { class: "sec rooms-sec", hidden: true }, h("div", { class: "sec__head" }, toggle), card, body);

  function setOpen(next) {
    open = !!next;
    toggle.setAttribute("aria-expanded", String(open));
    body.hidden = !open;
    if (open) showList();
  }

  function go(area) {
    selectArea(area.id);
    emit("fly-to", { x: area.label_at[0], y: area.label_at[1] });
  }

  function showList() {
    if (!open) return;
    const q = fold(find.value.trim());
    const hits = state.areas.filter((a) => !q || fold(a.name).includes(q) || fold(a.code).includes(q) || fold(a.kind_label || a.kind).includes(q))
      .slice().sort((a, b) => a.name.localeCompare(b.name, "en", { numeric: true }));
    list.replaceChildren(...hits.map((a) => {
      const row = h("button", { class: "rooms__row", type: "button", "aria-pressed": String(a.id === state.areaSelected), onclick: () => go(a) },
        h("span", { class: "rooms__name", text: a.name }),
        h("span", { class: "rooms__kind", text: [a.code && a.code !== a.name ? a.code : "", a.kind_label || a.kind].filter(Boolean).join(" · ") }));
      return h("li", {}, row);
    }));
    none.hidden = hits.length > 0;
    put(none, "No room matches “" + find.value.trim() + "”.");
  }

  function value(v) {
    if (v == null) return "–";
    if (typeof v === "object") return JSON.stringify(v);
    return String(v);
  }

  function showCard() {
    const a = state.areas.find((one) => one.id === state.areaSelected);
    card.hidden = !a;
    if (!a) return card.replaceChildren();
    const inIt = state.places.filter((p) => inside(a.polygon, p.x, p.y));
    const facts = Object.entries(a.facts || {});
    card.replaceChildren(...[
      h("div", { class: "room-card__head" },
        h("h3", { class: "room-card__name", text: a.name }),
        h("button", { class: "link", type: "button", text: "Close", onclick: () => selectArea(null) })),
      h("p", { class: "room-card__kind", text: [a.code, a.kind_label || a.kind, Math.round(a.area_m2) + " m²"].filter(Boolean).join(" · ") }),
      h("p", { class: "room-card__source" + (a.source === "operator" ? "" : " room-card__source--plan"), text: SOURCE[a.source] || a.source }),
      a.note ? h("p", { class: "room-card__note", text: a.note }) : null,
      facts.length ? h("table", { class: "room-card__facts" }, h("tbody", {}, ...facts.map(([k, v]) =>
        h("tr", {}, h("th", { scope: "row", text: String(k).replace(/_/g, " ") }), h("td", { text: value(v) }))))) : null,
      h("p", { class: "room-card__sub", text: inIt.length ? "Places in it" : "No places in it" }),
      inIt.length ? h("ul", { class: "room-card__places" }, ...inIt.map((p) => {
        const mark = sign(p.kind, groupOf(p.kind));
        return h("li", {}, h("button", { class: "room-card__place", type: "button", onclick: () => { selectPlace(p.id); emit("fly-to", { x: p.x, y: p.y }); } },
          mark, h("span", { text: p.name }), h("span", { class: "rooms__kind", text: labelOf(p.kind) })));
      })) : null,
    ].filter(Boolean));
  }

  function show() {
    const n = state.areas.length;
    section.hidden = !n || state.layers.areas === false;
    put(count, n ? String(n) : "");
    put(from, state.areasMadeFrom ? "From: " + state.areasMadeFrom : "");
    from.hidden = !state.areasMadeFrom;
    showList();
    showCard();
  }

  on("areas", show);
  on("areasMadeFrom", show);
  on("layers", show);
  on("places", showCard);
  on("areaSelected", () => { if (state.areaSelected && !open) setOpen(true); showCard(); showList(); });
  show();
  return section;
}
