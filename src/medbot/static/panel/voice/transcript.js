// The interview as text, in the call card: what the person says and what the operator says, as
// it is said. The words are made on the server (src/medbot/voice/interview.py), from the two
// sound paths themselves; this file only asks for them and shows them. A turn still being
// spoken is shown too, in grey, and grows. With the text comes what the robot's own side of the
// conversation is doing (src/medbot/voice/robot.py), and the switch that hands it over is sent from here.

import { h, put } from "../menu/dom.js";

const ASK_MS = 700;
const WHO = { scene: "The person", medic: "You", robot: "Cerber" };

// `said(text)`: one line for the operator, on the panel's own line at the foot of the menu.
// `interview(id)`: called once for each interview, when its id is known.
// `robot(r)`: called with what the server says about the robot's conversation, each time it is asked.
export function createTranscript({ said, interview = () => {}, robot = () => {} }) {
  const note = h("p", { class: "call__quiet", id: "turns-note" });
  // Said while an interview is on, and only then: the server sends both sound paths to the service.
  const cloud = h("p", { class: "call__quiet", id: "turns-cloud", hidden: true,
    text: "Written down by Gradium, a cloud service: while this is on, the sound of both of you leaves this laptop." });
  const list = h("ol", { class: "call__turns", id: "turns", "aria-label": "What was said" });
  const box = h("div", { class: "call__said" }, cloud, note, list);
  const rows = new Map(); // a turn's id -> its row
  let asking = 0, problem = null, known = null;

  async function ask(on, route = "/voice/operator/transcript") {
    const r = await fetch(route, on === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on }) });
    if (!r.ok) throw new Error(`the server answered ${r.status}`);
    return r.json();
  }

  function draw(s) {
    if (s.id && s.on && s.id !== known) { known = s.id; interview(s.id); }
    if (s.robot) robot(s.robot);
    const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 24; // the reader is at the end: stay there
    const seen = new Set();
    s.turns.forEach((turn, i) => {
      let row = rows.get(turn.id);
      if (!row) {
        row = { who: h("span", { class: "call__who" }), text: h("span", { class: "call__words" }) };
        row.item = h("li", { class: "call__turn" }, row.who, row.text);
        rows.set(turn.id, row);
      }
      put(row.who, WHO[turn.channel] || turn.channel);
      put(row.text, turn.text); // as text, never as HTML: these are words from a microphone
      row.item.dataset.channel = turn.channel;
      row.item.classList.toggle("is-open", !turn.final);
      if (list.children[i] !== row.item) list.insertBefore(row.item, list.children[i] || null);
      seen.add(turn.id);
    });
    for (const [id, row] of rows) if (!seen.has(id)) { row.item.remove(); rows.delete(id); }
    cloud.hidden = !s.on;
    note.hidden = s.turns.length > 0 && !s.problem;
    put(note, s.problem || "What is said will be written here.");
    note.classList.toggle("is-bad", !!s.problem);
    if (atEnd) box.scrollTop = box.scrollHeight;
    // A problem that comes up in the middle is also said once on the panel's line.
    if (s.problem && s.problem !== problem && s.turns.length) said(s.problem, "warn");
    problem = s.problem;
  }

  function forget() { rows.clear(); list.replaceChildren(); problem = null; known = null; }

  return {
    node: box,
    // With the operator's link: start an interview (or go on with the one that is on), and keep asking for its text.
    async start() {
      forget();
      clearInterval(asking);
      try { draw(await ask(true)); } catch (e) { draw({ turns: [], problem: `No transcript: ${e.message}.` }); }
      asking = setInterval(() => ask().then(draw).catch(() => {}), ASK_MS);
    },
    // The switch: the robot talks with the person while the operator is silent, or stops.
    async handover(on) {
      try { draw(await ask(on, "/voice/operator/handover")); } catch (e) { said(`Cerber could not be ${on ? "started" : "stopped"}: ${e.message}.`, "warn"); }
    },
    // `mine`: this page had the line to the phone. Only then is the interview this page's to end;
    // a second page that only listened leaves it alone.
    async stop(mine) {
      clearInterval(asking);
      asking = 0;
      if (!mine) return;
      try {
        const s = await ask(false);
        const turns = s.turns.filter((t) => t.final).length;
        if (s.file) said(`The interview is saved in the mission folder: ${turns} ${turns === 1 ? "turn" : "turns"}.`, "info");
        else if (s.problem) said(s.problem, "warn");
      } catch (e) { said(`The interview could not be ended: ${e.message}.`, "warn"); }
    },
  };
}
