// The incidents: the list, newest first, with a filter by type and by
// status. A click selects one and turns the camera to it; the selected one
// opens in place, and what is changed there is saved on leaving the field,
// or as soon as anything else takes the pointer (a pin dragged, the floor).
//
// The list is kept, not rebuilt: every change in `state.incidents` comes
// back here while the operator may be typing in a field, and a rebuilt
// field would lose the cursor.

import { state, on, emit } from "../state.js";
import { inWords } from "../areas.js";
import * as api from "../api.js";
import { h, put } from "./dom.js";
import { askOpen } from "./fold.js";
import { icon } from "./icons.js";
import { clock, place, STATUSES, statusWord } from "./words.js";

export function createIncidents() {
  const filter = { type: "", status: "" };
  const rows = new Map(); // id -> what makeRow returns

  const count = h("span", { class: "sec__count" });
  const byType = h("select", { class: "pick", "aria-label": "Filter by type", onchange: () => { filter.type = byType.value; show(); } });
  const byStatus = h("select", { class: "pick", "aria-label": "Filter by status", onchange: () => { filter.status = byStatus.value; show(); } },
    h("option", { value: "", text: "Any status" }), ...STATUSES.map(([value, text]) => h("option", { value, text })));
  const list = h("ul", { class: "incidents" });
  const empty = h("p", { class: "empty" });
  const showAll = h("button", { class: "link", type: "button", text: "Show all", onclick: clearFilter });
  const filters = h("div", { class: "filters" }, byType, byStatus);
  const part = h("section", { class: "sec" },
    h("div", { class: "sec__head" }, h("h2", { text: "Incidents" }), count),
    filters, list, empty);

  function clearFilter() {
    filter.type = filter.status = byType.value = byStatus.value = "";
    show();
  }
  const passes = (i) => (!filter.type || i.type === filter.type) && (!filter.status || i.status === filter.status);

  function showTypes() {
    byType.replaceChildren(h("option", { value: "", text: "All types" }), ...state.types.map((t) => h("option", { value: t.type, text: t.plural || t.label })));
    byType.value = filter.type;
  }

  // --- one row, and the form that opens under it ------------------------------------

  function makeRow(id) {
    const name = h("span", { class: "incident__name" });
    const status = h("span", { class: "incident__status" });
    const sign = h("span", { class: "incident__sign" });
    const head = h("button", { class: "incident__row", type: "button", "aria-expanded": "false" }, sign, name, status);
    const li = h("li", { class: "incident", "data-id": id }, head);
    const row = { id, li, head, name, status, sign, type: null, form: null };

    head.addEventListener("click", () => {
      const incident = state.incidents.find((i) => i.id === id);
      if (!incident) return;
      if (state.selected === id) return api.select(null); // a second click closes it
      api.select(id);
      emit("fly-to", { x: incident.x, y: incident.y });
    });
    return row;
  }

  function showRow(row, incident) {
    if (row.type !== incident.type) {
      row.type = incident.type;
      row.sign.replaceChildren(icon(incident.type));
    }
    put(row.name, incident.name + (incident.source === "sim" ? " (simulated)" : "") + inWords(incident.x, incident.y)); // a find of the simulated search
    put(row.status, statusWord(incident.status));
    row.li.dataset.status = incident.status;
    const open = incident.id === state.selected;
    row.li.classList.toggle("is-selected", open);
    row.head.setAttribute("aria-expanded", String(open));
    if (open && !row.form) {
      row.form = makeForm(incident.id);
      row.li.append(row.form.node);
    } else if (!open && row.form) {
      row.form.close(); // what was being typed is saved first
      row.form.node.remove();
      row.form = null;
    }
    if (row.form) row.form.show(incident);
  }

  function makeForm(id) {
    const now = () => state.incidents.find((i) => i.id === id);
    // Saves one field when it differs from what the incident has. A change
    // the server refuses (a second access point: 409) is said by the api in
    // the one line; here the fields go back to what the incident has.
    const save = async (field, value) => {
      const incident = now();
      if (!incident || incident[field] === value) return;
      if (!(await api.updateIncident(id, { [field]: value })) && now()) show(now(), true);
    };
    // Enter leaves a one-line field (and so saves it); Esc puts back what was there.
    const keys = (field) => (e) => {
      if (e.key === "Enter" && e.target.tagName !== "TEXTAREA") { e.preventDefault(); e.target.blur(); }
      if (e.key === "Escape") { e.target.value = (now() || {})[field] ?? ""; e.target.blur(); }
    };

    const saveName = () => {
      const typed = name.value.trim();
      if (typed) save("name", typed);
      else name.value = (now() || {}).name ?? ""; // a tag without a name cannot be found again
    };
    const saveOutcome = () => save("outcome", outcome.value.trim());
    const saveNote = () => save("note", note.value.trim());
    const name = h("input", { type: "text", maxlength: "80", autocomplete: "off", spellcheck: "false", onkeydown: keys("name"), onchange: saveName });
    const type = h("select", { onchange: () => save("type", type.value) });
    const statuses = STATUSES.map(([value, text]) => h("button", { class: "choice", type: "button", role: "radio", text, onclick: () => save("status", value) }));
    const outcome = h("input", { type: "text", maxlength: "200", autocomplete: "off", placeholder: "What came of it", onkeydown: keys("outcome"), onchange: saveOutcome });
    const note = h("textarea", { rows: "2", maxlength: "2000", placeholder: "What you see", onkeydown: keys("note"), onchange: saveNote });

    // A field is saved when it is left (`change`). But a pin dragged in the scene, a click on the
    // floor or on another pin do not leave it: the scene takes the pointer and the cursor stays where
    // it was. A note typed and then a pin moved was still only on this page. So a press anywhere but
    // in the field saves what the fields hold, and so does the form going away, and the page.
    const typed = [[name, saveName], [outcome, saveOutcome], [note, saveNote]];
    const flush = (but = null) => { for (const [control, write] of typed) if (control !== but) write(); };
    const life = new AbortController();
    document.addEventListener("pointerdown", (e) => flush(e.target), { capture: true, signal: life.signal });
    addEventListener("pagehide", () => flush(), { signal: life.signal });
    const close = () => { flush(); life.abort(); };
    const facts = h("p", { class: "form__facts" });

    // Delete, with one confirming step in the same place: no browser dialog.
    const foot = h("div", { class: "form__foot" });
    const ask = h("button", { class: "link link--bad", type: "button", text: "Delete", onclick: () => confirmDelete(true) });
    const sure = h("span", { class: "form__sure" });
    const yes = h("button", { class: "button button--bad", type: "button", text: "Delete", onclick: () => api.deleteIncident(id) });
    // Cancel stands where "Delete" was: a double click lands on it, not on the deleting.
    const no = h("button", { class: "button", type: "button", text: "Cancel", onclick: () => confirmDelete(false) });
    function confirmDelete(asking) {
      if (asking) {
        put(sure, "Delete " + ((now() || {}).name || "this tag") + "?");
        foot.replaceChildren(sure, yes, no);
        no.focus();
      } else {
        foot.replaceChildren(facts, ask);
        ask.focus();
      }
    }
    foot.append(facts, ask);
    foot.addEventListener("keydown", (e) => { if (e.key === "Escape" && foot.contains(no)) confirmDelete(false); });

    const field = (label, control) => h("label", { class: "field" }, h("span", { class: "field__name", text: label }), control);
    const node = h("div", { class: "incident__form" },
      field("Name", name),
      field("Type", type),
      h("div", { class: "field" }, h("span", { class: "field__name", id: "status-of-" + id, text: "Status" }),
        h("div", { class: "choices", role: "radiogroup", "aria-labelledby": "status-of-" + id }, ...statuses)),
      field("Outcome", outcome),
      field("Note", note),
      foot);

    // What the incident has now goes into every field the operator is not in.
    function show(incident, all = false) {
      const idle = (control) => all || document.activeElement !== control;
      if (idle(name)) name.value = incident.name;
      if (idle(outcome)) outcome.value = incident.outcome || "";
      if (idle(note)) note.value = incident.note || "";
      const known = state.types.some((t) => t.type === incident.type);
      const options = known ? state.types : state.types.concat({ type: incident.type, label: incident.type });
      if (type.options.length !== options.length) type.replaceChildren(...options.map((t) => h("option", { value: t.type, text: t.label })));
      if (idle(type)) type.value = incident.type;
      statuses.forEach((one, i) => {
        const chosen = STATUSES[i][0] === incident.status;
        one.setAttribute("aria-checked", String(chosen));
      });
      put(facts, "at " + place(incident.x, incident.y) + " m · placed " + clock(incident.created_at));
      if (foot.contains(sure)) put(sure, "Delete " + incident.name + "?");
    }
    return { node, show, close };
  }

  // --- the list ------------------------------------------------------------------------

  function show() {
    const all = state.incidents;
    const wanted = all.filter(passes).reverse(); // state has them oldest first
    const ids = new Set(wanted.map((i) => i.id));
    for (const [id, row] of rows) if (!ids.has(id)) { if (row.form) row.form.close(); row.li.remove(); rows.delete(id); }
    for (const incident of wanted) {
      if (!rows.has(incident.id)) rows.set(incident.id, makeRow(incident.id));
      showRow(rows.get(incident.id), incident);
    }
    // Put in order only when the order is wrong: moving a row takes the cursor out of its field.
    const order = wanted.map((i) => rows.get(i.id).li);
    if (order.length !== list.children.length || order.some((li, i) => list.children[i] !== li)) list.replaceChildren(...order);

    put(count, !all.length ? "" : wanted.length === all.length ? String(all.length) : wanted.length + " of " + all.length);
    filters.hidden = !all.length; // nothing to filter yet
    list.hidden = !wanted.length;
    empty.hidden = wanted.length > 0;
    if (!all.length) empty.replaceChildren("No incidents yet. Click a tag, then the map.");
    else if (!wanted.length) empty.replaceChildren("None with this type and status. ", showAll);
  }

  // The selected one must be seen: a filter that hides it is dropped, and the list turns to it.
  function showSelected() {
    const incident = state.incidents.find((i) => i.id === state.selected);
    if (incident) askOpen(part); // the section opens for an incident selected on the map
    if (incident && !passes(incident)) clearFilter();
    else show();
    const row = incident && rows.get(incident.id);
    if (row) row.li.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }

  // A new incident opens the section (fold.js): the first answer too, so a panel opened on a mission with
  // incidents shows them. One the operator closes again stays closed until the next one arrives.
  const known = new Set();
  on("incidents", () => {
    let fresh = false;
    for (const i of state.incidents) if (!known.has(i.id)) { known.add(i.id); fresh = true; }
    if (fresh) askOpen(part);
    show();
  });
  on("areas", show);
  on("layers", show);
  on("selected", showSelected);
  on("types", () => { showTypes(); show(); });
  showTypes();
  show();
  return part;
}
