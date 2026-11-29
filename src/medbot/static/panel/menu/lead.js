// Lead to safety (docs/lead.md): Cerber walks a person who can walk to the nearest exit by path, in short
// legs, slowly, and looks back after each leg that the person follows. With the simulation (twin/lead.py:
// state.twin.lead) or the real robot (medbot --allow-lead, lead/real.py: state.walk.lead).
//
// One row of the Mission section: the "Lead to safety" button, and the state at the right. Under the row, in place:
//   idle       "Ready"; off, and "No exit on the map", when the map has no exit (the line under says what to do)
//   planned    the exit and its metres by path at the right; the legs under the row; the path is drawn
//              (scene/lead.js). Confirm / Cancel, and a refusal, under the row
//   under way  the state in a few words at the right; the legs done, the person seen or not, what Cerber "says",
//              and the button that fits the state, under the row. Stop and Space end the lead (cerber.js).
// The simulated person (who follows, who stays behind) is behind "Options", closed at the start.

import { state, on, isReal } from "../state.js";
import * as api from "../api.js";
import { h, put } from "./dom.js";
import { leadWords, leadRowState } from "./words.js";
import { taskRow, options } from "./search.js";

// The simulated person's behaviour (twin/lead.py PERSONS): chosen before the confirm.
const PEOPLE = [["follows", "Follows"], ["stops", "Stops a while"], ["leaves", "Stays behind"], ["nobody", "Nobody there"]];

// The lead report shown now: the real robot's when the panel shows it, else the twin's.
export function currentLead() {
  return isReal() ? (state.walk ? state.walk.lead : null) : (state.twin ? state.twin.lead : null);
}

export function createLead() {
  // The row: the button that plans a lead, and the state at the right ("Ready", "Main entrance, 22 m", "Leading: leg 2 of 4").
  const plan = h("button", { class: "button task__go", type: "button", text: "Lead to safety",
    title: "Cerber walks a person who can walk slowly to the nearest exit by path, and checks that they follow. Nothing moves until you confirm.",
    onclick: () => act("plan") });
  const mark = h("span", { class: "mark", text: "simulated" });
  const title = h("span", { class: "task__statetext", text: "Ready" });
  const stateNode = h("span", { class: "task__state" }, mark, title);
  // Under the row, in place: the plan (Confirm / Cancel), or the lead under way, and a refusal.
  const line = h("p", { class: "task__line lead__line", text: " " });
  const person = h("p", { class: "task__line lead__person", hidden: true });
  const says = h("p", { class: "lead__says", hidden: true });
  const note = h("p", { class: "task__line lead__note", role: "status", hidden: true });
  const warn = h("p", { class: "task__line lead__warn", hidden: true });
  const fill = h("i");
  const bar = h("div", { class: "bar lead__bar", role: "progressbar", "aria-label": "Metres led of the path", hidden: true }, fill);
  const buttons = h("div", { class: "task__buttons lead__buttons" });
  const more = h("div", { class: "task__more" }, warn, line, bar, person, says, buttons, note);
  const pick = h("select", { class: "lead__pick sim-select", "aria-label": "The simulated person" },
    ...PEOPLE.map(([value, label]) => h("option", { value, text: label })));
  const opts = options("Options of Lead to safety", h("label", { class: "sim-pick lead__pickrow" }, h("span", { text: "Simulated person" }), pick));
  const block = h("div", { class: "lead", role: "group", "aria-label": "Lead to safety" }, taskRow(plan, stateNode, more, opts));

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
  let noteFor = null; // the lead state a refusal answered: once the lead moves on, the refusal is old and goes
  function say(text) {
    noteFor = text ? (currentLead() || {}).state || "idle" : null;
    note.hidden = !text;
    put(note, text || " ");
  }

  function show() {
    const real = isReal(), r = currentLead();
    block.hidden = real ? !(state.walk && state.walk.lead) : !state.map;
    if (block.hidden) return;
    const w = leadWords(r, real);
    if (noteFor && ((r && r.state) || "idle") !== noteFor) say(null);
    const key = JSON.stringify([w, real, state.online, busy]);
    if (key === shown) return; // the state comes 10 times a second
    shown = key;
    mark.classList.toggle("mark--walk", real);
    put(mark, real ? "real robot" : "simulated");
    mark.hidden = real; // the header's badge says "Real robot" once
    const idle = !r || r.state === "idle";
    // The row's state: short. A lead that cannot start says why under the row.
    put(title, leadRowState(w));
    stateNode.dataset.kind = w.kind;
    const planButton = w.buttons.find(([what]) => what === "plan");
    plan.disabled = !planButton || !!planButton[3] || busy || (!real && !state.online);
    // The ready line is the button's title; under the row only what the operator must read now.
    const lineText = idle && !w.off ? "" : w.line || "";
    put(line, lineText || " ");
    line.hidden = !lineText;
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
    opts.hidden = real || !(r && (r.state === "planned" || (r.state === "idle" && r.exits)));
    const rest = w.buttons.filter(([what]) => what !== "plan");
    buttons.hidden = !rest.length;
    buttons.replaceChildren(...rest.map(([what, label, big, off]) => h("button", {
      class: "button" + (big ? " button--go" : ""), type: "button", text: label,
      disabled: off || busy || (!real && !state.online), onclick: () => act(what),
    })));
    more.hidden = line.hidden && warn.hidden && bar.hidden && person.hidden && says.hidden && buttons.hidden && note.hidden;
  }
  for (const name of ["twin", "walk", "map", "online", "odom"]) on(name, show);
  show();
  return block;
}
