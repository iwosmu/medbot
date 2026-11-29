// The interview without connection (issue #6), in the call card: the switch that lets the phone on the
// robot talk to the person by itself when its link to this laptop is lost, what the phone is doing, and
// the interviews it made that way, once it has sent them here (src/medbot/voice/offline.py).
//
// The switch goes to the phone in medbot's ack (phonepose.py, "talk_when_lost"): the phone acts on it the
// next time it hears this laptop. The interviews come with their words; they are shown as text, never as
// HTML: they are words from a microphone, written down by the phone's own speech recogniser.

import { h, put } from "../menu/dom.js";

const ASK_MS = 2000;
const ENDED = {
  done: "all questions asked", no_answer: "no answer three times", time_up: "10 minutes are over",
  operator: "the medic came back or it was stopped", person_left: "the person left", error: "an error",
};
const WHY = { done: "all questions asked", no_answer: "no answer three times", time_up: "10 minutes are over", link_back: "the medic came back", stopped: "stopped on the phone" };

// `said(text, kind)`: one line for the operator, on the panel's own line.
export function createOffline({ said = () => {}, mock = false } = {}) {
  let armed = null, asking = 0;
  const seen = new Set();
  const swtch = h("button", { class: "switch", id: "talk-when-lost", type: "button", role: "switch", "aria-checked": "false",
    title: "The phone on the robot asks the person the fixed questions itself when it does not hear this laptop for 10 s. It records the answers and sends them here when the link is back.",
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
    const when = new Date(iv.started).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const rows = iv.qa.map((p) => h("li", { class: "call__turn" }, h("span", { class: "call__who", text: p.question }),
      h("span", { class: "call__words", text: p.answer || (iv.recognised_on_device ? "(sound, no words)" : "(in the sound file)") })));
    for (const q of iv.unanswered) rows.push(h("li", { class: "call__turn is-open" }, h("span", { class: "call__who", text: q }), h("span", { class: "call__words", text: "no answer" })));
    const notes = [`Ended: ${WHY[iv.ended_why] || iv.ended_why}.`, iv.recognised_on_device ? "Words written by the phone: it can mishear." : "No words written: the phone had no speech model. Listen to the sound file."];
    if (iv.text) notes.push(iv.text);
    return h("div", { class: "call__offline-item", "data-id": iv.id },
      h("p", { class: "call__offline-head", text: `Interview made without connection: ${count} · ${when}` }),
      h("ol", { class: "call__turns" }, ...rows),
      h("p", { class: "call__quiet", text: notes.join(" ") + ` In the mission folder as ${iv.id}.` }));
  }

  function draw(s) {
    node.hidden = !s.phone;
    if (!s.phone) return;
    armed = s.armed;
    swtch.setAttribute("aria-checked", String(armed === true));
    const words = [stateWords(s.state), armed === null ? "Not set from here: the phone's own switch decides." : "", s.problem || ""].filter(Boolean);
    put(quiet, words.join(" "));
    quiet.hidden = !words.length;
    const ids = s.interviews.map((iv) => iv.id).join(",");
    if (list.dataset.ids !== ids) {
      list.dataset.ids = ids;
      list.replaceChildren(...s.interviews.map(interview));
    }
    for (const iv of s.interviews) {
      if (seen.has(iv.id)) continue;
      seen.add(iv.id);
      said(`Interview made without connection: ${iv.answers} ${iv.answers === 1 ? "answer" : "answers"}. It is in the call card and the mission folder.`, "info");
    }
  }

  if (!mock) {
    ask().then(draw).catch(() => {});
    asking = setInterval(() => ask().then(draw).catch(() => {}), ASK_MS);
  }
  return { node, stop: () => clearInterval(asking) };
}
