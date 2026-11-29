// The call card (issue #6): Cerber's camera and the voice link, in the corner of the stage.
// The operator sees the person the robot has found, hears them through the phone on the robot,
// and holds Talk (or T) to speak to them.
//
// On the simulated twin (the panel does not show the real robot, and the camera is the stand-in's test
// picture or there is no video at all) the picture's place shows what the simulated Cerber would see:
// the scene drawn from the twin's pose (scene/index.js, setEye), labelled "Simulated view" on the
// picture. The camera's "source" comes from the Connections poller (menu/links.js, /api/links), which
// runs anyway: the simulated view opens no connection of its own. With the robot's camera the card is
// as it always was.
//
// It is on the stage and not in the menu because the menu scrolls: Talk must stay in sight, as
// Stop does. The card builds itself, brings its own look (style.js), and is wired by one line of
// main.js. It sends the robot nothing: sound and picture only (link.js, camera.js).
//
// When the operator has to stop talking, a switch hands the conversation to Cerber itself: the
// server then asks the person the interview's questions in an automatic voice
// (src/medbot/voice/robot.py). The card shows what it is doing; holding Talk takes the
// conversation back at once.
//
// A conversation also puts an "Injured person" tag on the map where the robot stands (pin.js).
// For that, and only for that, the card reads the panel's state (where the robot is, the tags)
// and uses two of api.js's functions, the ones that make and change a tag. api.js can also plan
// and start real walks: none of that is imported here, and a test holds the card to it.

import { state, on, emit, isReal } from "../state.js";
import { createIncident, updateIncident } from "../api.js";
import { odomNow } from "../odom.js";
import { h, put, typing } from "../menu/dom.js";
import { createLink } from "./link.js";
import { createCamera } from "./camera.js";
import { watchLinks } from "../menu/links.js";
import { createTranscript } from "./transcript.js";
import { createOffline } from "./offline.js";
import { TYPE, NOTE_MAX, pinFor, pinWords, pinOrigin, noteWith } from "./pin.js";
import { STYLE } from "./style.js";

// /panel?mock=1 asks the server for nothing (api.js): the card is shown, and stays still.
const MOCK = new URLSearchParams(location.search).has("mock");
// What Cerber's side of the conversation is doing, in the words of the card's line for it.
const ROBOT = {
  starting: ["getting its voice ready…", ""], "no phone": ["waits for the phone's microphone", "bad"], waits: ["waits while you talk", ""],
  listens: ["listening to the person", "ok"], thinks: ["thinking…", "ok"], speaks: ["talking to the person", "ok"], off: ["off", ""],
};
const LEVELS_MS = 80; // how often the two bars are drawn while the link is on; nothing is drawn while it is off
const SOURCE_WAIT_MS = 2000; // how long the camera waits for the first word on whose picture it is, before it just watches
// The simulated view's size in pixels, small and large: 16:9 as the camera's picture. Scaled to the card by CSS.
const EYE_SIZE = [640, 360], EYE_SIZE_LARGE = [1280, 720]; // the card is about 340 px wide: enough for a screen of two device pixels a pixel

const HEARS = {
  off: ["off", ""], starting: ["connecting…", ""], on: ["live", "ok"],
  waiting: ["phone's microphone is off", "bad"], lost: ["lost, trying again", "bad"], failed: ["no connection, trying again", "bad"],
};
const HEARD = {
  off: ["off", ""], starting: ["connecting…", ""], on: ["ready", "ok"], taken: ["another page is talking", "bad"],
  waiting: ["no connection, trying again", "bad"], lost: ["lost, trying again", "bad"], failed: ["no connection, trying again", "bad"],
  "no microphone": ["no microphone", "bad"],
};

// A camera, drawn here as the menu's icons are (menu/icons.js): a 16 x 16 grid, one filled shape,
// nothing from the network. Parsed as HTML, so the <svg> gets its namespace without this file naming it.
function cameraSign() {
  const box = document.createElement("template");
  box.innerHTML = '<svg class="call__sign" viewBox="0 0 16 16" aria-hidden="true" focusable="false"><path fill-rule="evenodd" d="M5.6 3.2 6.5 2h3l.9 1.2h2.1c.8 0 1.5.7 1.5 1.5v6.8c0 .8-.7 1.5-1.5 1.5h-9A1.5 1.5 0 0 1 2 11.5V4.7c0-.8.7-1.5 1.5-1.5zM8 5.4a2.7 2.7 0 1 0 0 5.4 2.7 2.7 0 0 0 0-5.4z"/></svg>';
  return box.content.firstChild;
}

// eye: the scene's setEye(canvas, drawn) (scene/index.js), or nothing when the page cannot draw 3D.
export function createVoice(stage, { eye = null } = {}) {
  const link = createLink("operator", { changed: show, said: (text) => text && emit("say", { text, kind: "warn" }) });
  let startedAt = 0;   // when Start was last pressed
  let spoken = false;  // Talk was used in this link: the first-words hint has done its work
  let pinned = false;  // this link's conversation has had its tag looked after
  let tagId = null;    // the conversation's tag, once there is one
  let interviewId = null;
  let origin = "";     // a tag this card made says so in its note: who placed it, from which position
  let levels = 0;
  let robot = null;    // what the server says Cerber's own side of the conversation is doing; null: nothing known
  let told = null;     // the last thing about it that the operator must not miss; null: no answer yet since Start
  // X with no voice link on: Cerber alone has the conversation. No link from this page, no microphone, no sound
  // here, no tag: the server's interview and the robot's voice only (/voice/operator/handover starts both).
  let solo = false;
  let soloHeard = false; // the server has said that Cerber is on: when it is off again, the conversation is over

  // --- the head and the picture ---------------------------------------------------------
  // A title and quiet links, as the menu's sections have. Nothing is laid over the picture but the
  // words "Simulated view", when it is the simulation's.
  let focused = false;
  const focusBtn = h("button", { class: "link", id: "voice-focus", type: "button", text: "Focus", onclick: () => setFocus(!focused) });
  const larger = h("button", { class: "link", type: "button", text: "Larger", onclick: () => { card.classList.toggle("is-large"); put(larger, card.classList.contains("is-large") ? "Smaller" : "Larger"); showSim(); } });
  const hide = h("button", { class: "link", type: "button", text: "Hide", onclick: () => fold(true) });
  const head = h("div", { class: "call__head" }, h("h2", { text: "Cerber's camera" }), focusBtn, larger, hide);
  // With no picture the place is a quiet grey with a camera on it, and one line that says why.
  const note = h("p", { class: "call__note", id: "note", text: MOCK ? "No camera in mock mode." : "Starting the camera…" });
  // The simulated view: a canvas the scene draws into, and the words that say what it is, on the picture itself.
  const simCanvas = h("canvas", { class: "call__sim", hidden: true, "aria-hidden": "true" });
  const simLabel = h("p", { class: "call__label", hidden: true, text: "Simulated view",
    title: "What the simulated Cerber would see, drawn from the twin's place on the map. Not the robot's camera." });
  const view = h("div", { class: "call__view", id: "preview" }, h("div", { class: "call__empty" }, cameraSign(), note), simCanvas, simLabel);

  // --- the voice link -------------------------------------------------------------------
  const lamp = h("i", { class: "lamp" });
  const nowText = h("span");
  const now = h("p", { class: "call__now", id: "now", role: "status" }, lamp, nowText);
  const start = h("button", { class: "call__start", id: "start", type: "button", text: "Talk with the person", disabled: MOCK, onclick: begin });

  const line = (name, id) => {
    const state = h("span", { class: "call__state", id: id + "-state" });
    const level = h("div", { class: "call__level", id: id + "-level", "aria-hidden": "true" }, h("i"));
    return { state, level, row: h("div", { class: "call__line" }, h("span", { text: name }), state, level) };
  };
  const person = line("The person", "in"), you = line("You", "out"), cerber = line("Cerber", "robot");
  // What both say, as text (issue #6: "their answer appears as text on the operator's screen").
  const transcript = createTranscript({ said: (text, kind) => emit("say", { text, kind }), interview: (id) => { interviewId = id; noteTheInterview(); },
    robot: (r) => {
      robot = r; link.hearRobot(r.on); tellAbout(r);
      if (solo && r.on) soloHeard = true;
      if (solo && soloHeard && !r.on) endSolo(); // Cerber ended by itself: save the interview, show the card as it was
      show();
    } });

  const talkLabel = h("span", { id: "talk-label", text: "Hold to talk" });
  const talk = h("button", { class: "call__talk", id: "talk", type: "button", "aria-keyshortcuts": "T" }, talkLabel, h("kbd", { text: "T" }));
  const hint = h("p", { class: "call__hint", text: "Say first who you are: “This is the rescue operator.”" });
  const take = h("button", { class: "button call__take", id: "take", type: "button", text: "Talk from this page instead", hidden: true,
    onclick: (e) => { e.currentTarget.blur(); link.take(); } });

  const open = h("button", { class: "switch", id: "open", type: "button", role: "switch", "aria-checked": "false", title: "Both of you can talk at once. Wear headphones.",
    onclick: () => link.setOpen(!link.open) }, h("span", { text: "Keep microphone open" }), h("i"));
  // In sight while the switch is on, not only in its title: a loudspeaker beside an open microphone howls.
  const wear = h("p", { class: "call__hint", id: "wear", hidden: true, text: "Wear headphones: both of you can talk at once." });
  // The second switch hands the conversation over. Talk still works: holding it stops Cerber in the middle of its word.
  const hand = h("button", { class: "switch", id: "handover", type: "button", role: "switch", "aria-checked": "false", "aria-keyshortcuts": "X",
    title: "When you stop talking, Cerber asks the person the interview's questions in an automatic voice (shortcut: X). Hold Talk at any moment to take the conversation back.",
    onclick: (e) => { e.currentTarget.blur(); transcript.handover(!(robot && robot.on)); } }, h("span", {}, "Let Cerber talk ", h("kbd", { text: "X" })), h("i"));
  const facts = h("p", { class: "call__facts", id: "facts", hidden: true });
  // On a low stage the numbers open under the body's edge: the body is scrolled to them.
  const more = h("button", { class: "link", type: "button", text: "Details", onclick: () => { facts.hidden = !facts.hidden; if (!facts.hidden) facts.scrollIntoView({ block: "nearest" }); } });
  const end = h("button", { class: "link link--bad", id: "end", type: "button", text: "End the voice link", onclick: finish });

  const live = h("div", { class: "call__live", hidden: true }, person.row, you.row, cerber.row, transcript.node, take, talk, hint, open, wear, hand,
    h("div", { class: "call__foot" }, more, end), facts);
  // The phone's own interview when its link to this laptop is lost (offline.js): shown with or without the voice link.
  const offline = createOffline({ said: (text, kind) => emit("say", { text, kind }), mock: MOCK });
  const card = h("section", { class: "call", id: "call", "aria-label": "Cerber's camera and the voice link" },
    h("style", { text: STYLE }), head, view, h("div", { class: "call__body" }, now, start, live, offline.node));

  // Folded away it is one small button in the same corner. The link goes on, and T still talks.
  const pillLamp = h("i", { class: "lamp" });
  const pillText = h("span", { text: "Camera and voice" });
  const pill = h("button", { class: "call-pill", type: "button", hidden: true, onclick: () => fold(false) }, pillLamp, pillText);
  function fold(away) { card.hidden = away; pill.hidden = !away; showSim(); }

  // --- the picture: Cerber's camera, or the simulated view ------------------------------------
  let source = null;  // the camera's "source" in /api/links: "robot", "stand-in", "none"; null until it is known
  let simOn = false, eyeKey = "";
  const bornAt = performance.now();
  const simulated = () => !!eye && !MOCK && !isReal() && (source === "stand-in" || source === "none");
  // The robot's camera is watched when the picture is not the simulated one, once its source is known (or not soon).
  const cameraAllowed = () => !simulated() && (source !== null || performance.now() - bornAt > SOURCE_WAIT_MS);
  let camera = null;

  function showSim() {
    const sim = simulated();
    if (sim !== simOn) {
      simOn = sim;
      view.classList.toggle("is-sim", sim);
      simLabel.hidden = !sim;
      card.setAttribute("aria-label", sim ? "Simulated view and the voice link" : "Cerber's camera and the voice link");
      if (sim) {
        camera?.stop("");
        put(note, "Waiting for the simulation…");
      } else {
        simCanvas.hidden = true;
        put(note, "Starting the camera…");
      }
    }
    // The scene draws only while the view is shown: not for a folded card, not for the robot's camera.
    const [w, h_] = card.classList.contains("is-large") || focused ? EYE_SIZE_LARGE : EYE_SIZE;
    const key = sim && !card.hidden ? w + "x" + h_ : "";
    if (key === eyeKey) return;
    eyeKey = key;
    if (!key) return eye?.(null);
    simCanvas.width = w;
    simCanvas.height = h_;
    eye(simCanvas, (drawn) => {
      simCanvas.hidden = !drawn;
      if (!drawn) put(note, "Waiting for the simulation…");
    });
  }
  // The last answer counts even when it is old: whose picture it is does not change while medbot runs.
  watchLinks((answer) => {
    const c = answer && answer.links && answer.links.find((i) => i.id === "camera");
    const said = c ? c.source || "robot" : source; // a medbot from before "source": the robot's camera, as before
    if (said !== source) { source = said; showSim(); }
  });
  on("odom", showSim);
  on("walk", showSim);

  // --- the conversation's tag ----------------------------------------------------------------
  // Once this page has the line to the phone: a page that only listens tags nothing, the page
  // that talks has done it. Made with the panel's own function, and not selected: a selected tag
  // opens its form, and T does nothing while a field has the focus.
  async function pin() {
    const real = isReal();
    const odom = real ? odomNow(state.odom, performance.now()) : null;
    const where = pinFor({ real, look: odom && odom.look, robot: state.odom && state.odom.pose, twin: state.twin && state.twin.pose, incidents: state.incidents });
    let name = null;
    if (where.existing) tagId = where.existing.id;
    else if (where.at) {
      const made = await createIncident({ type: TYPE, x: where.at.x, y: where.at.y }); // it says so itself when it cannot
      if (!made) return;
      tagId = made.id;
      name = made.name;
      origin = pinOrigin(where);
    }
    emit("say", { text: pinWords(where, name), kind: where.why ? "warn" : "info" });
    noteTheInterview();
  }
  // The tag's note says how the tag got there (when this card made it) and names the interview, so
  // the file can be found from the map. The id, never the words.
  function noteTheInterview() {
    const tag = tagId && state.incidents.find((i) => i.id === tagId);
    if (!tag) return;
    let note = tag.note || "";
    if (origin && !note.includes(origin)) note = note ? origin + "\n" + note : origin;
    if (interviewId) note = noteWith(note, interviewId);
    if (note.length > NOTE_MAX) return; // the server takes no longer note: the operator's own words stay as they are
    if (note !== (tag.note || "")) updateIncident(tag.id, { note });
  }

  // --- Cerber's own side of the conversation ------------------------------------------------
  // What the operator must not miss is said once on the panel's line: that the person needs them,
  // that Cerber stopped by itself, that something does not work.
  // The server keeps these after a conversation has ended. So the first answer after Start says nothing: it is
  // the last conversation's, or one this operator joins and reads in the card. And the person can only need
  // the operator back while Cerber is the one talking.
  function tellAbout(r) {
    const words = r.on && r.wants_medic ? "The person needs you: Cerber asks you back to the conversation." : r.ended || r.problem || "";
    if (told !== null && words && words !== told) emit("say", { text: words, kind: "warn" });
    told = words;
  }
  // The line for Cerber in the card: what it is doing now.
  function cerberNow() {
    // "Open" only when sound is really sent: with no microphone the switch does nothing, and Cerber goes on talking.
    if (link.open && link.sending && robot.state !== "starting") return ["silent while your microphone is open", ""];
    if (link.holding) return ROBOT.waits; // at once, not when the server is next asked
    if (robot.state === "waits" && !link.holding && robot.in_s) return [`takes over in ${robot.in_s} s`, ""];
    return ROBOT[robot.state] || ROBOT.off;
  }

  // --- start, end, Talk -------------------------------------------------------------------
  // A new conversation: the link to the phone, and the transcript. Resolves when the server has the conversation.
  function startLink() {
    startedAt = Date.now();
    spoken = false;
    pinned = false; tagId = null; interviewId = null; origin = "";
    robot = null; told = null;
    link.start();
    return transcript.start();
  }
  // Cerber alone: the interview and the robot's voice, nothing from this page but the two requests.
  async function startSolo() {
    solo = true; soloHeard = false;
    robot = null; told = null;
    show();
    await transcript.start();
    if (solo) await transcript.handover(true);
    show();
  }
  async function endSolo() {
    if (!solo) return;
    solo = false; soloHeard = false;
    await transcript.handover(false);
    await transcript.stop(true); // the interview is this page's: end and save it
    robot = null;
    show();
  }
  function begin(e) {
    e.currentTarget.blur(); // Space is Stop on this page: a button that kept the focus would take it as a press
    startLink();
  }
  function finish() {
    if (solo && !link.on) return void endSolo();
    if (Date.now() - startedAt <= 800) return; // sooner is the second half of a double click on Start
    // The interview is this page's to end unless another page has the line to the phone. This page has the
    // line when its own talk link is on. When it is not (no microphone, or the line is taken), the server
    // says whether anybody sends there: nobody, and this page's End ends what its Start began; somebody, and
    // that is the operator who talks, whose interview and whose Cerber a listening page must not end.
    transcript.stop(link.heard === "on" || !transcript.someoneTalks);
    robot = null;
    link.end();
  }

  talk.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return; // the main button, a finger or a pen's tip: the right button opens a menu, not the microphone
    talk.setPointerCapture(e.pointerId);
    link.hold("button");
  });
  for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) talk.addEventListener(name, () => link.release("button"));
  // T from anywhere on the page, except while the operator types: a tag's name with a "t" in it
  // must not open the microphone. X starts and ends Cerber's Gemini interview: alone when no voice link is on, as the switch when one is.
  // Not Space: Space is Stop, and one key must not mean two things.
  document.addEventListener("keydown", (e) => {
    if (e.repeat || e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
    if (e.code === "KeyT") link.hold("key");
    if (e.code === "KeyX" && !MOCK) {
      e.preventDefault();
      if (!link.on) {
        // No link from this page: Cerber alone talks with the person. X again ends it.
        if (solo) endSolo();
        else startSolo();
      } else {
        transcript.handover(!(robot && robot.on));
      }
    }
  });
  document.addEventListener("keyup", (e) => { if (e.code === "KeyT") link.release("key"); });
  // A key let go in another window never reaches this page: let Talk go when the page loses focus.
  addEventListener("blur", () => link.releaseAll());
  document.addEventListener("visibilitychange", () => { if (document.hidden) link.releaseAll(); });

  // While a tag is dragged from the menu the card gets out of its way: the floor under it shows,
  // and the tag lands where the operator sees it land.
  on("tag-drag", ({ phase }) => card.classList.toggle("is-under", phase === "start" || phase === "move"));

  // --- what the card shows -----------------------------------------------------------------

  // One sentence: what the link is doing now, and what to do next. With it, how the lamp looks.
  function sentence() {
    const hears = link.hears === "on", heard = link.heard === "on";
    if (link.heard === "taken" && hears) return ["You hear the person. Another page has the line to the phone.", "warn"];
    // "Connecting…" only while something is being connected. What was tried and refused has its own sentence below.
    const trying = (way) => way === "starting" || way === "off";
    if (!hears && !heard && link.heard !== "taken" && (trying(link.hears) || trying(link.heard))) return ["Connecting…", ""];
    if (link.hears === "waiting") return ["Waiting for the phone on the robot. Its microphone is not on yet.", "warn"];
    if (link.hears === "failed") return ["No sound: medbot's sound server does not answer. Trying again…", "warn"];
    if (!hears) return ["The sound from the phone is lost. Trying again…", "warn"];
    if (robot && robot.on && !link.holding && !link.open) {
      const back = link.mic && heard ? " Hold Talk to take over." : "";
      if (robot.wants_medic) return [`The person needs you.${link.mic && heard ? " Hold Talk to speak to them." : ""}`, "warn"];
      if (["speaks", "thinks", "listens"].includes(robot.state)) return [`Cerber is talking with the person.${back}`, "ok"];
    }
    if (!link.mic) return ["You hear the person. They cannot hear you: this page has no microphone.", "warn"];
    if (!heard) return [trying(link.heard) ? "You hear the person. Your microphone is still connecting…" : "You hear the person. They cannot hear you yet: your microphone has no connection. Trying again…", "warn"];
    if (link.open) return ["The line is open both ways.", "ok"];
    if (link.holding) return ["The person hears you. Let go to listen.", "ok"];
    return ["You hear the person. Hold Talk to speak.", "ok"];
  }

  // Cerber alone: one sentence, Cerber's line, what is said, and the way to end it. Nothing of the operator's link.
  function showSolo() {
    start.hidden = true;
    now.hidden = false;
    live.hidden = false;
    for (const part of [person.row, you.row, take, talk, hint, open, wear, hand, more, facts]) part.hidden = true;
    cerber.row.hidden = false;
    put(end, "End Cerber's interview (X)");
    const r = robot;
    const [text, kind] = r && r.on ? ROBOT[r.state] || ROBOT.off : r && r.problem ? ["cannot talk", "bad"] : ROBOT.starting;
    put(cerber.state, text);
    cerber.state.dataset.kind = kind;
    const words = r && r.problem ? r.problem : r && r.wants_medic ? "The person asks for a human." : r && r.on ? "Cerber is talking with the person. Press X to end." : "Starting Cerber's interview…";
    put(nowText, words);
    lamp.className = "lamp" + (r && (r.problem || r.wants_medic) ? " is-warn" : r && r.on ? " is-on" : "");
    pillLamp.className = lamp.className;
    put(pillText, "Cerber talks · X to end");
  }

  function show() {
    card.classList.toggle("is-solo", solo && !link.on);
    if (solo && !link.on) return showSolo();
    const live_ = link.on;
    start.hidden = live_;
    now.hidden = !live_;
    live.hidden = !live_;
    for (const part of [person.row, you.row, talk, open, hand, more]) part.hidden = false; // what Cerber alone hid
    put(end, "End the voice link");
    if (live_) {
      const [words, kind] = sentence();
      put(nowText, words);
      lamp.className = "lamp" + (kind === "ok" ? " is-on" : kind === "warn" ? " is-warn" : "");
      const silent = link.quiet && link.hears === "on";
      const [inText, inKind] = HEARS[link.hears];
      put(person.state, silent ? "silent while you talk" : inText);
      person.state.dataset.kind = silent ? "" : inKind;
      person.level.classList.toggle("is-silent", silent); // the bar still moves, in grey: the person makes a sound you do not hear
      let [outText, outKind] = HEARD[link.heard];
      if (link.heard === "on") outText = link.sending ? "the phone hears you" : "ready, not sending";
      put(you.state, outText);
      you.state.dataset.kind = outKind;

      const taken = link.heard === "taken";
      if (link.heard === "on" && !pinned && !MOCK) { pinned = true; pin(); }
      if (link.holding) spoken = true;
      take.hidden = !taken;
      talk.disabled = !link.mic || link.open || taken; // on another page's line a held Talk would reach nobody
      talk.classList.toggle("is-held", link.holding);
      put(talkLabel, link.open && link.mic ? "Your microphone is open" : link.holding ? "Talking… let go to listen" : "Hold to talk");
      hint.hidden = spoken || link.open;
      open.setAttribute("aria-checked", String(link.open));
      open.disabled = !link.mic; // nothing to keep open
      wear.hidden = !link.open;
      const talks = !!(robot && robot.on);
      hand.setAttribute("aria-checked", String(talks));
      cerber.row.hidden = !talks;
      if (talks) { const [text, kind] = cerberNow(); put(cerber.state, text); cerber.state.dataset.kind = kind; }
      put(facts, link.numbers || "No numbers yet.");
    }
    pillLamp.className = lamp.className && live_ ? lamp.className : "lamp";
    put(pillText, !live_ ? "Camera and voice" : robot && robot.on ? "Cerber talks · hold T to take over" : "Voice link on · hold T to talk");
    // The two bars are drawn only while the link is on: a page that stands still draws nothing.
    if (live_ && !levels) levels = setInterval(drawLevels, LEVELS_MS);
    if (!live_ && levels) { clearInterval(levels); levels = 0; setLevel(person.level, 0); setLevel(you.level, 0); setLevel(cerber.level, 0); }
  }
  const setLevel = (bar, value) => { bar.firstElementChild.style.width = `${Math.round(value * 100)}%`; };
  function drawLevels() {
    const l = link.levels();
    setLevel(person.level, l.in);
    setLevel(you.level, l.out);
    setLevel(cerber.level, l.robot);
  }

  function setFocus(on_) {
    focused = !!on_;
    if (focused) fold(false);
    card.classList.toggle("is-focus", focused);
    document.body.classList.toggle("is-interview-focus", focused);
    larger.hidden = focused;
    hide.hidden = focused;
    put(focusBtn, focused ? "Show map" : "Focus");
    try {
      const url = new URL(location.href);
      if (focused) url.searchParams.set("view", "interview");
      else url.searchParams.delete("view");
      history.replaceState(null, "", url);
    } catch {}
    showSim();
  }

  stage.append(card, pill);
  if (new URLSearchParams(location.search).get("view") === "interview") setFocus(true);
  if (!MOCK) camera = createCamera(view, note, { allowed: cameraAllowed });
  showSim();
  show();
  return { link };
}
