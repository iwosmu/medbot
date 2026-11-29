// The places in the menu (src/medbot/places.py, docs/places.md): add one (pick the kind, click the map,
// name it), the list in two groups, one open for editing (name, note, Move, Delete with a confirm), and
// the nearest way out and AED from the selected person tag or from Cerber, by path on the map.
// A click on a row turns the camera to the place.

import { state, on, emit, isReal } from "../state.js";
import { inWords, areaAt } from "../areas.js";
import { addPlace, changePlace, removePlace, selectPlace, setAdding, labelOf, groupOf, showNearest as drawNearest, askNearest, NEAREST } from "../places.js";
import { h, put } from "./dom.js";
import { askOpen } from "./fold.js";
import { sign } from "../../places-icons.js";
import { num, place as at } from "./words.js";
import { svgElement } from "../../svg.js";

// "Main entrance (Hall)": the room a place is in, in brackets, when the Rooms layer is on.
const roomOf = (p) => { const a = state.layers.areas !== false && areaAt(p.x, p.y); return a ? " (" + a.name + ")" : ""; };

const SOURCE = { operator: "put or checked by the operator", plan: "from a building plan, not checked", scan: "from a scan, not checked" };
// A place the operator did not put or check carries a small mark in the list, until they move it or press "It is here".
const UNCHECKED = { plan: "from the plan, not checked", scan: "from the scan, not checked" };

export function createPlaces() {
  const count = h("span", { class: "sec__count" });
  const add = h("button", { class: "link", type: "button", text: "Add place", "aria-expanded": "false", onclick: () => toggleAdd() });
  const head = h("div", { class: "sec__head" }, h("h2", { text: "Places" }), count, add);

  // --- add: the kinds, then a click on the map -----------------------------------------
  const kinds = h("div", { class: "place-kinds" });
  const asking = h("p", { class: "place-ask", role: "status" });
  const cancel = h("button", { class: "button", type: "button", text: "Cancel", onclick: () => { setAdding(null); toggleAdd(false); } });
  const adding = h("div", { class: "place-add", hidden: true }, kinds, h("div", { class: "place-ask__row" }, asking, cancel));
  let addOpen = false;
  function toggleAdd(open = !addOpen) {
    addOpen = open;
    adding.hidden = !open;
    add.setAttribute("aria-expanded", String(open));
    if (!open && state.placeAdding && !state.placeAdding.move) setAdding(null);
    showAdding();
  }
  function showKinds() {
    kinds.replaceChildren(...state.placeKinds.map((k) => h("button", {
      class: "chip place-chip", type: "button", "data-kind": k.kind, "aria-pressed": "false",
      onclick: () => setAdding(state.placeAdding && state.placeAdding.kind === k.kind ? null : { kind: k.kind }),
    }, sign(k.kind, k.group), h("span", { text: k.label }))));
    showAdding();
  }
  function showAdding() {
    const a = state.placeAdding;
    for (const chip of kinds.children) chip.setAttribute("aria-pressed", String(!!(a && a.kind === chip.dataset.kind)));
    const moving = a && a.move && state.places.find((p) => p.id === a.move);
    put(asking, moving ? "Click the map where " + moving.name + " goes. Esc cancels."
      : a ? "Click the map where the " + labelOf(a.kind).toLowerCase() + " is. Esc cancels." : "Pick a kind, then click the map.");
    cancel.hidden = !a;
    document.documentElement.toggleAttribute("data-placing-place", !!a);
  }

  // --- the nearest way out and AED ---------------------------------------------------------
  const nearFromText = h("span");
  const askAgain = h("button", { class: "link nearest__again", type: "button", text: "Ask again", hidden: true, onclick: () => askNearest(true) });
  const nearFrom = h("p", { class: "nearest__from" }, nearFromText, askAgain);
  const nearRows = NEAREST.map((n) => {
    const swatch = h("i", { class: "nearest__swatch nearest__swatch--" + n.key });
    const text = h("span", { class: "nearest__text" });
    const row = h("button", { class: "nearest__row", type: "button", onclick: () => pick(n) }, swatch, text);
    return { n, row, text };
  });
  // A line with a place: its path drawn (a second click hides it), the camera to the place. A line with none of the
  // kind on the map: Add place with that kind, ready for the click on the map.
  function pick(n) {
    const a = (state.nearest || {})[n.key];
    if (a && a.place) {
      const again = state.nearestShown === n.key;
      drawNearest(again ? null : n.key); // the camera stays: the whole way is in view more often than not
      return;
    }
    if (state.placeEditable && !state.places.some((p) => n.kinds.includes(p.kind))) {
      toggleAdd(true);
      setAdding({ kind: n.kinds[0] });
    }
  }
  const nearest = h("div", { class: "nearest", hidden: true }, nearFrom, ...nearRows.map((r) => r.row));
  function showNearest() {
    const near = state.nearest;
    nearest.hidden = !near || !state.map;
    if (nearest.hidden) return;
    put(nearFromText, "From " + near.from.name + (near.from.person ? "" : " · select a person tag to ask from there"));
    askAgain.hidden = !isReal(); // with the real robot the panel asks only when told: a search never competes with driving
    for (const { n, row, text } of nearRows) {
      const a = near[n.key];
      const none = !state.places.some((p) => n.kinds.includes(p.kind));
      let line;
      if (none) line = state.placeEditable ? n.none : n.none.replace(/: add one$/, "");
      else if (!a) line = n.words + ": –";
      else if (a.place) line = n.words + ": " + a.place.name + roomOf(a.place) + ", " + num(a.path_m, 0) + " m" + (a.by === "straight" ? " in a straight line" : "")
        + (a.guessed ? " · crosses floor from the plan, not scanned" : "");
      else line = n.words + ": " + (a.reason || "none");
      put(text, line);
      row.classList.toggle("nearest__row--add", none);
      row.classList.toggle("nearest__row--stale", !none && !!(a && a.stale));
      row.disabled = none ? !state.placeEditable : !(a && a.place);
      row.setAttribute("aria-pressed", String(!none && state.nearestShown === n.key));
      row.title = none ? "" : a && a.stale ? "An older answer: " + (a.reason || "the planner is busy") + "."
        : a && a.by === "path" ? "By path on the map, for the robot's body" + (a.guessed ? ", partly over floor from the building plan that nobody scanned" : "") + ". Click to draw the path."
        : a && a.reason ? a.reason : "";
    }
  }

  // --- the list, in two groups ---------------------------------------------------------------
  const lists = h("div", { class: "place-groups" });
  const empty = h("p", { class: "empty" });
  const rows = new Map(); // id -> row
  const groups = new Map(); // group -> { node, list }

  function groupNode(group) {
    if (!groups.has(group)) {
      const list = h("ul", { class: "incidents places" });
      // Closed at the start, as the rooms are: 23 rows between the tags and the layers was most of the menu.
      // The nearest of each stays in sight above; a group opens for a place selected in it.
      const title = h("summary", { class: "place-group__name", text: state.placeGroups[group] || group });
      groups.set(group, { node: h("details", { class: "place-group", "data-group": group }, title, list), list, title });
    }
    return groups.get(group);
  }

  function makeRow(id) {
    const name = h("span", { class: "incident__name" });
    const unchecked = h("span", { class: "place-row__unchecked" });
    const names = h("span", { class: "place-row__names" }, name, unchecked);
    const kind = h("span", { class: "incident__status" });
    const mark = h("span", { class: "incident__sign" });
    const headBtn = h("button", { class: "incident__row", type: "button", "aria-expanded": "false" }, mark, names, kind);
    const li = h("li", { class: "incident place-row", "data-id": id }, headBtn);
    const row = { id, li, head: headBtn, name, unchecked, kind, mark, shownKind: null, form: null };
    headBtn.addEventListener("click", () => {
      const p = state.places.find((one) => one.id === id);
      if (!p) return;
      if (state.placeSelected === id) return selectPlace(null);
      selectPlace(id);
      emit("fly-to", { x: p.x, y: p.y });
    });
    return row;
  }

  function showRow(row, p) {
    if (row.shownKind !== p.kind) {
      row.shownKind = p.kind;
      row.mark.replaceChildren(sign(p.kind, groupOf(p.kind)));
    }
    put(row.name, p.name);
    put(row.unchecked, UNCHECKED[p.source] || "");
    row.unchecked.hidden = !UNCHECKED[p.source];
    put(row.kind, labelOf(p.kind) + inWords(p.x, p.y)); // "Exit · in Hall"
    const open = p.id === state.placeSelected;
    row.li.classList.toggle("is-selected", open);
    row.head.setAttribute("aria-expanded", String(open));
    if (open && !row.form) {
      row.form = makeForm(p.id);
      row.li.append(row.form.node);
    } else if (!open && row.form) {
      row.form.close();
      row.form.node.remove();
      row.form = null;
    }
    if (row.form) row.form.show(p);
  }

  function makeForm(id) {
    const now = () => state.places.find((p) => p.id === id);
    const save = async (field, value) => {
      const p = now();
      if (!p || p[field] === value) return;
      if (!(await changePlace(id, { [field]: value })) && now()) show(now(), true);
    };
    const keys = (field) => (e) => {
      if (e.key === "Enter" && e.target.tagName !== "TEXTAREA") { e.preventDefault(); e.target.blur(); }
      if (e.key === "Escape") { e.target.value = (now() || {})[field] ?? ""; e.target.blur(); }
    };
    const saveName = () => {
      const typed = name.value.trim();
      if (typed) save("name", typed);
      else name.value = (now() || {}).name ?? ""; // a place without a name cannot be found again
    };
    const saveNote = () => save("note", note.value.trim());
    const name = h("input", { type: "text", maxlength: "80", autocomplete: "off", spellcheck: "false", onkeydown: keys("name"), onchange: saveName });
    const note = h("textarea", { rows: "2", maxlength: "2000", placeholder: "Where exactly, what to know", onkeydown: keys("note"), onchange: saveNote });
    const typed = [[name, saveName], [note, saveNote]];
    const flush = (but = null) => { for (const [control, write] of typed) if (control !== but) write(); };
    const life = new AbortController();
    document.addEventListener("pointerdown", (e) => flush(e.target), { capture: true, signal: life.signal });
    addEventListener("pagehide", () => flush(), { signal: life.signal });
    const close = () => { flush(); life.abort(); };

    const facts = h("p", { class: "form__facts" });
    const move = h("button", { class: "button", type: "button", text: "Move", onclick: () => setAdding({ move: id }) });
    // From the plan or a scan: the operator saw it there. The mark in the list goes; the place stays where it is.
    const check = h("button", { class: "button", type: "button", text: "It is here", title: "Checked: the place is where the map shows it", onclick: () => changePlace(id, { source: "operator" }) });
    const foot = h("div", { class: "form__foot" });
    const ask = h("button", { class: "link link--bad", type: "button", text: "Delete", onclick: () => confirmDelete(true) });
    const sure = h("span", { class: "form__sure" });
    const yes = h("button", { class: "button button--bad", type: "button", text: "Delete", onclick: () => removePlace(id) });
    const no = h("button", { class: "button", type: "button", text: "Cancel", onclick: () => confirmDelete(false) });
    function confirmDelete(asking_) {
      if (asking_) {
        put(sure, "Delete " + ((now() || {}).name || "this place") + "?");
        foot.replaceChildren(sure, yes, no);
        no.focus();
      } else {
        foot.replaceChildren(...buttons());
        ask.focus();
      }
    }
    const buttons = () => [...(UNCHECKED[(now() || {}).source] ? [check] : []), move, ask];
    foot.append(...buttons());
    foot.addEventListener("keydown", (e) => { if (e.key === "Escape" && foot.contains(no)) confirmDelete(false); });
    const field = (label, control) => h("label", { class: "field" }, h("span", { class: "field__name", text: label }), control);
    const node = h("div", { class: "incident__form" }, field("Name", name), field("Note", note), facts, foot);

    function show(p, all = false) {
      const idle = (control) => all || document.activeElement !== control;
      if (idle(name)) name.value = p.name;
      if (idle(note)) note.value = p.note || "";
      put(facts, labelOf(p.kind) + inWords(p.x, p.y) + " · at " + at(p.x, p.y) + " m · " + (SOURCE[p.source] || p.source));
      const want = buttons();
      if (!foot.contains(sure) && (want.length !== foot.children.length || want.some((b, i) => foot.children[i] !== b))) foot.replaceChildren(...want);
    }
    return { node, show, close };
  }

  function show() {
    const ps = state.places;
    put(count, ps.length ? String(ps.length) : "");
    add.hidden = !state.placeEditable;
    if (!state.placeEditable && addOpen) toggleAdd(false);
    const live = new Set();
    const byGroup = new Map();
    for (const p of ps) {
      const g = groupOf(p.kind);
      if (!byGroup.has(g)) byGroup.set(g, []);
      byGroup.get(g).push(p);
    }
    const order = [...Object.keys(state.placeGroups), ...[...byGroup.keys()].filter((g) => !(g in state.placeGroups))];
    const shown = [];
    for (const g of order) {
      const these = (byGroup.get(g) || []).slice().sort((a, b) => kindIndex(a.kind) - kindIndex(b.kind) || a.name.localeCompare(b.name));
      if (!these.length) continue;
      const one = groupNode(g);
      put(one.title, (state.placeGroups[g] || g) + " · " + these.length);
      if (these.some((p) => p.id === state.placeSelected)) one.node.open = true;
      const items = these.map((p) => {
        live.add(p.id);
        let row = rows.get(p.id);
        if (!row) rows.set(p.id, (row = makeRow(p.id)));
        showRow(row, p);
        return row.li;
      });
      // In order, moving only what moved: a field being typed in keeps its cursor.
      items.forEach((li, i) => { if (one.list.children[i] !== li) one.list.insertBefore(li, one.list.children[i] || null); });
      while (one.list.children.length > items.length) one.list.lastElementChild.remove();
      shown.push(one.node);
    }
    for (const [id, row] of rows) if (!live.has(id)) { if (row.form) row.form.close(); row.li.remove(); rows.delete(id); }
    shown.forEach((node, i) => { if (lists.children[i] !== node) lists.insertBefore(node, lists.children[i] || null); });
    while (lists.children.length > shown.length) lists.lastElementChild.remove();
    empty.hidden = ps.length > 0 && !state.placeError;
    empty.classList.toggle("empty--warn", !!state.placeError);
    put(empty, state.placeError ? "The places file cannot be read, so medbot started with no places and does not write over it. Fix the file or move it away, then start medbot again. " + state.placeError
      : !state.map ? "No map: start medbot with --map to put places on it."
      : state.placeEditable ? "No places yet. Add the exits, the ways in and the emergency equipment of this building." : "No places on this map.");
    showNearest();
    showAdding();
  }
  const kindIndex = (kind) => { const i = state.placeKinds.findIndex((k) => k.kind === kind); return i < 0 ? 99 : i; };

  on("placeKinds", showKinds);
  on("placeAdding", showAdding);
  for (const name of ["places", "placeSelected", "placeGroups", "placeEditable", "placeError", "map"]) on(name, show);
  on("nearest", showNearest);
  on("areas", show);
  on("nearestShown", showNearest);
  on("walk", showNearest);
  on("odom", showNearest);
  on("place-drop", openNameBox);
  showKinds();
  show();

  // A section that opens and closes (fold.js): it opens by itself for a place selected or a route picked on the map.
  const part = h("section", { class: "sec places-sec" }, head, adding, nearest, lists, empty);
  on("placeSelected", () => { if (state.placeSelected) askOpen(part); });
  on("nearestShown", () => { if (state.nearestShown) askOpen(part); });
  return part;
}

// --- the name box of a new place: where the click fell ---------------------------------------

let closeBox = null;
// As the tags' name box: a press elsewhere closes it, and when that press is on the floor it must not walk Cerber there.
let closingPress = false;
export const pressClosedPlaceBox = () => closingPress;
function openNameBox({ kind, x, y, clientX, clientY }) {
  if (closeBox) closeBox();
  const label = labelOf(kind);
  const used = new Set(state.places.map((p) => p.name));
  let n = 1 + state.places.filter((p) => p.kind === kind).length;
  while (used.has(label + " " + n)) n++;
  const suggested = label + " " + n;
  const input = h("input", { class: "namebox__name", type: "text", value: suggested, maxlength: "80", "aria-label": "Name of the new " + label.toLowerCase(), autocomplete: "off", spellcheck: "false" });
  const save = h("button", { class: "namebox__save", type: "button", "aria-label": "Save", title: "Save" });
  save.append(svgElement("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, [["path", { d: "M3.5 8.5l3 3 6-7", fill: "none", stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round" }]]));
  const card = h("div", { class: "namebox__card" }, h("div", { class: "namebox__row" }, input, save), h("p", { class: "namebox__hint", text: label + " · Enter saves · Esc cancels" }));
  const mark = sign(kind, groupOf(kind));
  mark.classList.add("namebox__sign");
  const box = h("div", { class: "namebox", role: "dialog", "aria-label": "Name the place" }, mark, card);
  document.body.append(box);
  const size = { width: card.offsetWidth, height: card.offsetHeight }, gap = 20, edge = 8;
  const left = Math.max(edge, Math.min(innerWidth - size.width - edge, clientX - size.width / 2));
  const above = clientY - gap - size.height >= edge;
  const top = above ? clientY - gap - size.height : Math.min(innerHeight - size.height - edge, clientY + gap);
  card.style.translate = Math.round(left) + "px " + Math.round(top) + "px";
  mark.style.translate = clientX + "px " + clientY + "px";

  const life = new AbortController();
  function close() {
    life.abort();
    box.remove();
    if (closeBox === close) closeBox = null;
  }
  closeBox = close;
  async function accept() {
    input.disabled = save.disabled = true;
    const made = await addPlace({ kind, x, y, name: input.value.trim() || suggested });
    if (!made) { input.disabled = save.disabled = false; return input.focus(); }
    close();
  }
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); accept(); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
  });
  save.addEventListener("click", accept);
  document.addEventListener("pointerdown", (e) => {
    if (card.contains(e.target)) return;
    close();
    closingPress = true;
    const over = new AbortController();
    const forget = () => { over.abort(); setTimeout(() => { closingPress = false; }, 0); };
    for (const end of ["pointerup", "pointercancel"]) addEventListener(end, forget, { capture: true, signal: over.signal });
  }, { signal: life.signal, capture: true });
  input.focus();
  input.select();
}
