// Lead to safety (docs/lead.md): Cerber walks a person who can walk to the nearest exit by path, in short
// legs, slowly, and looks back after each leg that the person follows. With the simulation (twin/lead.py:
// state.twin.lead) or the real robot (medbot --allow-lead, lead/real.py: state.walk.lead).
//
//   idle       "Lead to safety"; off, and saying "Add an exit on the map first", when the map has no exit
//   planned    the plan card: the exit, its metres by path, the legs; the path is drawn (scene/lead.js). Confirm / Cancel
//   under way  a status card: the state in a few words, the legs done, the person seen or not, what Cerber "says",
//              and one big button that fits the state. Stop and Space stay where they are and end the lead (cerber.js).

import { state, on, isReal } from "../state.js";
import * as api from "../api.js";
import { h, put } from "./dom.js";
import { leadWords } from "./words.js";

// The simulated person's behaviour (twin/lead.py PERSONS): chosen before the confirm.
const PEOPLE = [["follows", "Follows"], ["stops", "Stops a while"], ["leaves", "Stays behind"], ["nobody", "Nobody there"]];

// The lead report shown now: the real robot's when the panel shows it, else the twin's.
export function currentLead() {
  return isReal() ? (state.walk ? state.walk.lead : null) : (state.twin ? state.twin.lead : null);
}

export function createLead() {
  const title = h("p", { class: "mode", text: "Lead to safety" });
  const line = h("p", { class: "reading__more lead__line", text: " " });
  const person = h("p", { class: "reading__more lead__person", hidden: true });
  const says = h("p", { class: "lead__says", hidden: true });
  const note = h("p", { class: "reading__more lead__note", hidden: true });
  const warn = h("p", { class: "reading__more lead__warn", hidden: true });
  const fill = h("i");
  const bar = h("div", { class: "bar lead__bar", role: "progressbar", "aria-label": "Metres led of the path", hidden: true }, fill);
  const pick = h("select", { class: "lead__pick", "aria-label": "The simulated person" },
    ...PEOPLE.map(([value, label]) => h("option", { value, text: label })));
  const pickRow = h("label", { class: "reading__more lead__pickrow", hidden: true }, "Simulated person ", pick);
  const buttons = h("div", { class: "lead__buttons" });
  const mark = h("span", { class: "mark", text: "simulated" });
  const block = h("section", { class: "readings lead", "aria-label": "Lead to safety" },
    h("div", { class: "reading" }, h("p", { class: "reading__name" }, "Lead to safety", mark), title, line, warn, bar, person, says, pickRow, note, buttons));

  let busy = false, shown = "";
  async function act(what) {
    if (busy) return;
    const r = currentLead() || {};
    const body = { do: what };
    if (what === "go") Object.assign(body, { id: r.id, person: pick.value });
    busy = true;
    say(null);
    const answer = await api.lead(body, isReal());
    busy = false;
    if (answer && answer.t === "rejected") say(answer.detail || "Not now.");
    shown = "";
    show();
  }
  function say(text) {
    note.hidden = !text;
    put(note, text || " ");
  }

  function show() {
    const real = isReal(), r = currentLead();
    block.hidden = real ? !(state.walk && state.walk.lead) : !state.map;
    if (block.hidden) return;
    const w = leadWords(r, real);
    const key = JSON.stringify([w, real, state.online, busy]);
    if (key === shown) return; // the state comes 10 times a second
    shown = key;
    mark.classList.toggle("mark--walk", real);
    put(mark, real ? "real robot" : "simulated");
    put(title, w.title);
    title.dataset.mode = "lead-" + w.kind;
    put(line, w.line || " ");
    warn.hidden = !w.warn;
    put(warn, w.warn || " ");
    person.hidden = !w.person;
    put(person, w.person || " ");
    says.hidden = !w.says;
    put(says, w.says || " ");
    bar.hidden = w.progress === null || w.progress === undefined;
    if (!bar.hidden) {
      fill.style.width = Math.round(100 * w.progress) + "%";
      bar.setAttribute("aria-valuenow", String(Math.round(100 * w.progress)));
    }
    pickRow.hidden = real || !(r && (r.state === "planned" || (r.state === "idle" && r.exits)));
    buttons.replaceChildren(...w.buttons.map(([what, label, big, off]) => h("button", {
      class: "button" + (big ? " button--go lead__big" : ""), type: "button", text: label,
      disabled: off || busy || (!real && !state.online), onclick: () => act(what),
    })));
  }
  for (const name of ["twin", "walk", "map", "online", "odom"]) on(name, show);
  show();
  return block;
}
