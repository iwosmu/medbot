// The fire drill in the page (docs/drill.md): starts the worker, keeps the drill's clock (play, pause, 1x to 8x,
// scrub), asks the worker for the state at each moment, and writes what it got into `state`:
//
//   state.drill       { phase: "off" | "placing" | "working" | "ready" | "failed", ... } and the event "drill"
//   state.drillFrame  the last frame: smoke and heat over the drill's box, the open heads, the alarm; event "drill-frame"
//   state.drillRoute  the drill's way out, for the animated paths (scene/fx/paths.js); event "drillRoute"
//
// A SIMULATION. Nothing here sends anything to the server, the robot or the hub: the map's cells are read, as the
// scene reads them, and the rest stays in this page. The panel has no way for the page to write the mission log,
// so the drill's log (drill.started, drill.event, drill.ended, each with simulated: true) is kept in the card.

import { state, emit } from "../state.js";
import { nearestFrom } from "../places.js";
import { serve } from "./worker.js";
import { clock, DURATION_S } from "./model.js";

const FRAME_MS = 100;            // the drill's state is asked for ten times a second while it plays
export const SPEEDS = [1, 2, 4, 8];
const SEED = 1;                  // one seed: the same fire in the same place plays the same drill

const OFF = { phase: "off" };
state.drill = OFF;
state.drillFrame = null;
state.drillRoute = null;

function set(name, value) {
  state[name] = value;
  emit(name, value);
}
const patch = (more) => set("drill", { ...state.drill, ...more });

let worker = null, asked = 0, waiting = false, timer = 0, lastTick = 0, logged = new Set(), sawSmoky = false, sawClosed = false;

function makeWorker() {
  try {
    return new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
  } catch (e) {
    // No module workers here: the same code in the page. Slower to start; the clock and the pictures still run.
    console.warn("drill: no worker, the model runs in the page", e);
    const page = { onmessage: null, postMessage: (data) => setTimeout(() => there.onmessage && there.onmessage({ data }), 0), terminate() {} };
    const there = { onmessage: null, postMessage: (data) => setTimeout(() => page.onmessage && page.onmessage({ data }), 0) };
    serve(there);
    return page;
  }
}

function log(kind, data) {
  const d = state.drill;
  const line = { kind, simulated: true, t: data.t ?? d.t ?? 0, text: data.text, data: { ...data, simulated: true } };
  patch({ log: [...(d.log || []), line] });
}

// --- the operator's side ----------------------------------------------------------------------

// "Fire drill": the next click on the map is where the fire starts.
export function placeFire() {
  if (state.drill.phase === "working") return;
  stop(false);
  set("drill", { phase: "placing", log: state.drill.log });
}
export function cancel() { if (state.drill.phase === "placing") set("drill", { ...OFF, log: state.drill.log }); }

// main.js asks this first on every click on the floor. True: the click was the drill's.
export function drillTakesClick(x, y) {
  if (state.drill.phase !== "placing") return false;
  begin(x, y);
  return true;
}
addEventListener("keydown", (e) => { if (e.key === "Escape") cancel(); });

async function begin(x, y) {
  const m = state.map;
  if (!m) return set("drill", { phase: "failed", why: "No map: the drill needs one." });
  set("drill", { phase: "working", fire: { x, y } });
  let cells, walkable = null;
  try {
    cells = await bytes(m.cells);
    if (m.walkable) walkable = await bytes(m.walkable).catch(() => null);
  } catch (e) {
    return set("drill", { phase: "failed", why: "The map's cells did not load: " + e.message });
  }
  if (state.drill.phase !== "working" || state.map !== m) return;
  worker = makeWorker();
  worker.onmessage = (e) => onWorker(e.data);
  worker.onerror = (e) => { set("drill", { phase: "failed", why: "The drill's worker stopped: " + (e.message || "no reason given") }); stop(false); };
  const places = state.places.map((p) => ({ id: p.id, kind: p.kind, name: p.name, x: p.x, y: p.y }));
  worker.postMessage({ t: "start", map: { width: m.width, height: m.height, resolution: m.resolution, origin: m.origin }, cells, walkable, fire: { x, y }, seed: SEED, places }, [cells, ...(walkable ? [walkable] : [])]);
}

// Only this page's own server: a path such as /api/map/cells. Anything else is refused, never fetched.
function sameOrigin(address) {
  const url = new URL(address, location.origin);
  if (url.origin !== location.origin) throw new Error(address + " is not on this page's server");
  return url;
}

async function bytes(address) {
  const r = await fetch(sameOrigin(address));
  if (!r.ok) throw new Error(address + " answered " + r.status);
  return r.arrayBuffer();
}

function onWorker(m) {
  if (m.t === "failed") { set("drill", { phase: "failed", why: m.why }); stop(false); return; }
  if (m.t === "ready") {
    logged = new Set();
    sawSmoky = sawClosed = false;
    const { t: _, ...facts } = m;
    set("drill", { ...facts, phase: "ready", t: 0, playing: true, speed: state.drill.speed || 4, log: [] });
    log("drill.started", { t: 0, text: "Fire drill started (simulation)", x: m.fire.x, y: m.fire.y, seed: m.seed });
    passEvents(0);
    lastTick = performance.now();
    timer = setInterval(tick, FRAME_MS);
    ask(0);
    return;
  }
  if (m.t === "frame") {
    waiting = false;
    if (m.id !== asked || state.drill.phase !== "ready") return; // an answer to a question no longer asked
    set("drillFrame", m);
    const r = m.route;
    set("drillRoute", r ? { ...r, label: "Exit" } : null);
    if (r && r.smoky && !sawSmoky) { sawSmoky = true; log("drill.event", { t: m.time, kind: "smoky", text: "The usual way out is in smoke: the way shown goes round it" }); }
    if (r && r.closed && !sawClosed) { sawClosed = true; log("drill.event", { t: m.time, kind: "no_way", text: "No clear way out from here" }); }
  }
}

// What the time passed: each of the run's events once, in the drill's log.
function passEvents(t) {
  for (const e of state.drill.events || []) {
    const key = e.kind + ":" + e.t;
    if (e.t > t || logged.has(key) || e.kind === "fire" || e.kind === "end") continue;
    logged.add(key);
    log("drill.event", { ...e, text: e.text });
  }
}

function ask(time) {
  if (!worker || waiting) return;
  waiting = true;
  asked++;
  const from = nearestFrom();
  worker.postMessage({ t: "frame", id: asked, time, from: from ? { x: from.x, y: from.y } : null });
}

function tick() {
  const d = state.drill, now = performance.now();
  const gap = Math.min(250, now - lastTick); // a tab in the background: the drill does not leap ahead
  lastTick = now;
  if (d.phase !== "ready" || document.hidden) return;
  if (d.playing) {
    const t = Math.min(DURATION_S, d.t + (gap / 1000) * d.speed);
    patch({ t, playing: t < DURATION_S });
    passEvents(t);
    if (t >= DURATION_S) end("the end of the drill");
  }
  ask(state.drill.t);
}

export function play(on = !state.drill.playing) {
  const d = state.drill;
  if (d.phase !== "ready") return;
  const t = on && d.t >= DURATION_S ? 0 : d.t;
  if (t === 0 && on && d.t >= DURATION_S) { logged = new Set(); sawSmoky = sawClosed = false; }
  patch({ playing: on, t });
}
export function setSpeed(v) { if (SPEEDS.includes(v)) patch({ speed: v }); }
// The time line: to any moment of the drill. Paused there? It stays paused.
export function seek(t) {
  const d = state.drill;
  if (d.phase !== "ready") return;
  const to = Math.max(0, Math.min(DURATION_S, t));
  patch({ t: to });
  passEvents(to);
  waiting = false; // the newest question wins
  ask(to);
}

function end(why) {
  log("drill.ended", { t: state.drill.t, text: "Fire drill ended at " + clock(state.drill.t) + " (" + why + ")" });
}

// Reset: the drill is gone, the scene and the way out are as before.
export function reset() {
  const d = state.drill;
  if (d.phase === "ready" && d.t < DURATION_S) end("reset");
  stop(true);
}

function stop(clear) {
  clearInterval(timer);
  timer = 0;
  if (worker) { worker.postMessage({ t: "stop" }); worker.terminate(); worker = null; }
  waiting = false;
  set("drillFrame", null);
  set("drillRoute", null);
  // The last drill's log stays in the card after Reset, until the next drill starts.
  if (clear) set("drill", state.drill.log && state.drill.log.length ? { ...OFF, log: state.drill.log } : OFF);
}
