// The interview as text, in the call card: what the person says and what the operator says, as
// it is said. The words are made on the server (src/medbot/voice/interview.py), from the two
// sound paths themselves; this file only asks for them and shows them. A turn still being
// spoken is shown too, in grey, and grows. With the text comes what the robot's own side of the
// conversation is doing (src/medbot/voice/robot.py), and the switch that hands it over is sent from here.

import { h, put } from "../menu/dom.js";

const ASK_MS = 700;
const WHO = { scene: "The person", medic: "You", robot: "Cerber" };
const END_PX = 24; // this near the end of the text counts as at the end
const START_MS = 6000; // an interview whose start is not answered in this time is taken for not started; the card goes on asking
const OFF = "Nothing is written down: the interview was ended. End the voice link and start it again.";

// `said(text)`: one line for the operator, on the panel's own line at the foot of the menu.
// `interview(id)`: called once for each interview, when its id is known.
// `robot(r)`: called with what the server says about the robot's conversation, each time it is asked.
export function createTranscript({ said, interview = () => {}, robot = () => {} }) {
  const note = h("p", { class: "call__quiet", id: "turns-note" });
  // Said while an interview is on, and only then: the server sends both sound paths to the service.
  const cloud = h("p", { class: "call__quiet", id: "turns-cloud", hidden: true,
    text: "Written down by Gradium, a cloud service: while this is on, the sound of both of you leaves this laptop." });
  // A log for a screen reader: a new turn is read out when there is a pause, and one still being spoken
  // ("aria-busy" on its row) is left until it is whole.
  const list = h("ol", { class: "call__turns", id: "turns", role: "log", "aria-live": "polite", "aria-label": "What was said" });
  const box = h("div", { class: "call__said" }, cloud, note, list);
  const rows = new Map(); // a turn's id -> its row
  let asking = 0, problem = null, known = null;
  let someone = false; // a page sends on the operator's path now (the server's word, from the last answer)
  let run = 0;        // counts every start and every stop: an answer that comes after either is not shown
  let again = false;  // an interview that was off was started again, once since start()
  let waking = false; // that request is on its way
  // The text follows its end until the reader scrolls away from it. Kept from the box's own scroll events, not
  // measured when the text is drawn: a box that was made smaller, or was folded away, is not at its end any
  // more, and the reader did not move it.
  let follow = true;
  box.addEventListener("scroll", () => { if (box.clientHeight) follow = box.scrollHeight - box.scrollTop - box.clientHeight < END_PX; });

  async function ask(on, route = "/voice/operator/transcript") {
    const r = await fetch(route, on === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on }) });
    if (!r.ok) throw new Error(`the server answered ${r.status}`);
    return r.json();
  }

  // The answer, or an error when it does not come in time. The request itself is left alone: its answer, if
  // one comes after all, is in what the server says next.
  const within = (ms, answer) => Promise.race([answer, new Promise((_, no) => setTimeout(() => no(new Error("the server does not answer")), ms))]);

  function draw(s) {
    // Does somebody send on the operator's path now? The server's own listener says: "waiting" is nobody.
    if (s.channels) someone = !["waiting", "off"].includes(s.channels.medic);
    if (s.id && s.on && s.id !== known) { known = s.id; interview(s.id); }
    if (s.robot) robot(s.robot);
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
      row.item.setAttribute("aria-busy", String(!turn.final));
      if (list.children[i] !== row.item) list.insertBefore(row.item, list.children[i] || null);
      seen.add(turn.id);
    });
    for (const [id, row] of rows) if (!seen.has(id)) { row.item.remove(); rows.delete(id); }
    cloud.hidden = !s.on;
    // Off with no reason given, while this page is on the link: it was ended from elsewhere and could not be started again.
    const bad = s.problem || (s.on ? null : OFF);
    note.hidden = s.turns.length > 0 && !bad;
    put(note, bad || "What is said will be written here.");
    note.classList.toggle("is-bad", !!bad);
    if (follow) box.scrollTop = box.scrollHeight;
    // A problem that comes up in the middle is also said once on the panel's line.
    if (bad && bad !== problem && (s.turns.length || bad === OFF)) said(bad, "warn");
    problem = bad;
  }

  // One question for the text. An interview that is off with no problem while this page is on the link was
  // ended from another page (its End), or by the server when nobody asked for a minute: it is started again,
  // once. Only once: each start opens the speech-to-text streams.
  async function poll(mine) {
    if (waking) return;
    let s = await ask();
    if (mine !== run || waking) return;
    if (!s.on && !s.problem && !again) {
      again = waking = true;
      try { s = await within(START_MS, ask(true)); } catch { /* still off: draw() says so */ }
      waking = false;
      if (mine !== run) return;
    }
    draw(s);
  }

  function forget() { someone = false; rows.clear(); list.replaceChildren(); problem = null; known = null; again = waking = false; follow = true; }

  return {
    node: box,
    // With the operator's link: start an interview (or go on with the one that is on), and keep asking for its text.
    async start() {
      const mine = ++run;
      forget();
      clearInterval(asking);
      let s;
      try { s = await within(START_MS, ask(true)); } catch (e) { s = { turns: [], problem: `No transcript: ${e.message}.` }; }
      if (mine !== run) return; // ended, or started again, before the server answered: that one's to show
      draw(s);
      asking = setInterval(() => poll(mine).catch(() => {}), ASK_MS);
    },
    // The switch: the robot talks with the person while the operator is silent, or stops.
    async handover(on) {
      const mine = run;
      try { const s = await ask(on, "/voice/operator/handover"); if (mine === run) draw(s); } catch (e) { said(`Cerber could not be ${on ? "started" : "stopped"}: ${e.message}.`, "warn"); }
    },
    // Is a page sending on the operator's path, as far as the server last said? For a page that does not
    // send itself this means: another page has the line.
    get someoneTalks() { return someone; },
    // `mine`: the interview is this page's to end, which it is unless another page has the line to the
    // phone. A second page that only listens leaves it alone.
    async stop(mine) {
      run++;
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
