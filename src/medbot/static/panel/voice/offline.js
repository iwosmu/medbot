// The interview without connection (issue #6), in the call card: the switch that lets the phone on the
// robot talk to the person by itself when its link to this laptop is lost, what the phone is doing, and
// the interviews it made that way, once it has sent them here (src/medbot/phonefind.py, read by /voice/offline).
//
// The switch goes to the phone in medbot's ack (phonepose.py, "talk_when_lost"): the phone acts on it the
// next time it hears this laptop. The interviews come with their words; they are shown as text, never as
// HTML: they are words from a microphone, written down by the phone's own speech recognition. No sound is kept.
// An interview with no answer at all is not shown and not announced: it says nothing the medic can use, and a
// night of tests leaves a pile of them. Its tag on the map and its pictures in the mission folder stay.

import { h, put } from "../menu/dom.js";

const ASK_MS = 2000;
const ENDED = {
  done: "all questions asked", no_answer: "no answer", operator: "the medic came back or it was stopped",
  person_left: "the person left", error: "the phone's voice or speech recognition failed",
};

// `said(text, kind)`: one line for the operator, on the panel's own line.
export function createOffline({ said = () => {}, mock = false } = {}) {
  let armed = null, asking = 0, first = true;
  const seen = new Set();
  const TITLE = "The phone on the robot asks the person the fixed questions itself when it does not hear this laptop for 10 s. It writes the answers down (no sound is kept) and sends them here when the link is back.";
  const swtch = h("button", { class: "switch", id: "talk-when-lost", type: "button", role: "switch", "aria-checked": "false", title: TITLE,
    onclick: (e) => { e.currentTarget.blur(); arm(armed !== true); } }, h("span", { text: "Talk to the person when the link is lost" }), h("i"));
  const quiet = h("p", { class: "call__quiet", id: "offline-note" });
  const list = h("div", { class: "call__offline-list", id: "offline-interviews" });
  const node = h("div", { class: "call__offline", hidden: true }, swtch, quiet, list);

  async function ask(body) {
    const r = await fetch("/voice/offline", body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(`the server answered ${r.status}`);
    return r.json();
  }

  async function arm(on) {
    try { draw(await ask({ armed: on })); } catch (e) { said(`The switch could not be set: ${e.message}.`, "warn"); }
  }

  function stateWords(s) {
    if (!s || s.state === "none" || s.state === "unknown") return "";
    if (s.state === "running") return "The phone talks to the person by itself now.";
    return `The phone's own interview ended: ${ENDED[s.why] || "reason not known"}.`;
  }

  function interview(iv) {
    const count = `${iv.answers} ${iv.answers === 1 ? "answer" : "answers"}`;
    const when = new Date(iv.started * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const rows = iv.qa.map((p) => h("li", { class: "call__turn" }, h("span", { class: "call__who", text: p.question }), h("span", { class: "call__words", text: p.answer })));
    for (const q of iv.unanswered) rows.push(h("li", { class: "call__turn is-open" }, h("span", { class: "call__who", text: q }), h("span", { class: "call__words", text: "no answer" })));
    const notes = [`Ended: ${ENDED[iv.reason] || iv.reason}.`, "Words written by the phone's own speech recognition: it can mishear. No sound was kept."];
    notes.push(iv.on_map ? "An Injured person tag marks where the robot stood." : "Not on the map: the phone did not know where it was.");
    if (iv.pictures) notes.push(`${iv.pictures} ${iv.pictures === 1 ? "picture" : "pictures"} in the mission folder.`);
    return h("div", { class: "call__offline-item", "data-id": iv.id },
      h("p", { class: "call__offline-head", text: `Interview made without connection: ${count} · ${when}` }),
      h("ol", { class: "call__turns" }, ...rows),
      h("p", { class: "call__quiet", text: notes.join(" ") }));
  }

  function draw(s) {
    node.hidden = !s.phone;
    if (!s.phone) return;
    armed = s.armed;
    swtch.setAttribute("aria-checked", String(armed === true));
    swtch.title = armed === null ? TITLE + " Not set from here yet: the phone's own switch decides." : TITLE;
    const words = [stateWords(s.state), s.finds_on ? "" : "medbot takes no interviews from the phone: start it with --phone-find."].filter(Boolean);
    put(quiet, words.join(" "));
    quiet.hidden = !words.length;
    const shown = s.interviews.filter((iv) => iv.answers > 0);
    const ids = shown.map((iv) => iv.id).join(",");
    if (list.dataset.ids !== ids) {
      list.dataset.ids = ids;
      list.replaceChildren(...shown.map(interview));
    }
    for (const iv of shown) {
      if (seen.has(iv.id)) continue;
      seen.add(iv.id);
      if (first) continue; // the ones there when the page opened are shown, not announced
      said(`Interview made without connection: ${iv.answers} ${iv.answers === 1 ? "answer" : "answers"}. It is in the call card and the mission folder.`, "info");
    }
    first = false;
  }

  if (!mock) {
    ask().then(draw).catch(() => {});
    asking = setInterval(() => ask().then(draw).catch(() => {}), ASK_MS);
  }
  return { node, stop: () => clearInterval(asking) };
}
