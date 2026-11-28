// The places of the map (src/medbot/places.py, docs/places.md): exits, ways in, stairs, the elevator,
// assembly points, and the emergency equipment. Their own part of the panel, beside api.js: it loads
// them, changes them through /api/places, and asks /api/places/nearest for the nearest way out and AED.
// It writes only its own parts of `state`, and sends their events:
//
//   places        the places, as the server has them         placeKinds   [{kind, label, group}]
//   placeGroups   {way: "Ways out and in", ...}              placeEditable  false without a map
//   placeSelected a place's id, or null                      placeAdding  {kind} or {move: id} while the next click is a place's
//   nearest       {from: {x, y, name}, aed, bleed, exit} | null: each one /api/places/nearest's answer
//   nearestShown  the key of the one whose path the scene draws ("aed", "bleed", "exit"), or null: a click on its line
//
// A place is information: nothing here walks the twin or the robot. /panel?mock=1 keeps them in the page.

import { state, on, emit, isReal } from "./state.js";
import { robotPose } from "./odom.js";

const MOCK = new URLSearchParams(location.search).has("mock");
const PERSON = new Set(["casualty", "sim_person"]); // the tags of a person: the nearest is asked from there when one is selected
const MOVED_M = 0.4;   // the robot moved this far: ask the nearest again
const ASK_MS = 1000;   // at most once a second
const RETRY_MS = 2000; // the planner was busy: ask again after this
// The lines of "Nearest …", in this order. AED and the Stop the bleed kit first: what a rescuer needs fastest.
export const NEAREST = [
  { key: "aed", kinds: ["aed"], words: "Nearest AED", none: "No AED on this map yet: add one" },
  { key: "bleed", kinds: ["bleeding_control_kit"], words: "Nearest Stop the bleed kit", none: "No Stop the bleed kit on this map yet: add one" },
  { key: "exit", kinds: ["exit", "entry"], words: "Nearest exit", none: "No exit on this map yet: add one" },
];

const MOCK_KINDS = [
  ["aed", "AED", "equipment"], ["bleeding_control_kit", "Stop the bleed kit", "equipment"], ["exit", "Exit", "way"], ["entry", "Entry for rescuers", "way"], ["assembly_point", "Assembly point", "way"], ["stairs", "Stairs", "way"],
  ["elevator", "Elevator", "way"], ["first_aid_kit", "First aid kit", "equipment"], ["stretcher", "Stretcher", "equipment"],
  ["fire_extinguisher", "Fire extinguisher", "equipment"], ["fire_alarm", "Fire alarm", "equipment"],
].map(([kind, label, group]) => ({ kind, label, group }));

function set(name, value) {
  state[name] = value;
  emit(name, value);
}
const say = (text, kind = "info") => emit("say", { text, kind });

async function ask(method, path, body) {
  const r = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
  if (!r.ok) {
    let why = "";
    try { why = (await r.json()).detail || ""; } catch { /* no JSON in the answer */ }
    throw new Error(why ? String(why) : path + " answered " + r.status);
  }
  return r.status === 204 ? null : r.json();
}

export const labelOf = (kind) => (state.placeKinds.find((k) => k.kind === kind) || { label: String(kind).replace(/_/g, " ") }).label;
export const groupOf = (kind) => (state.placeKinds.find((k) => k.kind === kind) || { group: "equipment" }).group;

// --- loading, and what other tabs changed ------------------------------------------------

let mockSeq = 0;
async function load() {
  if (MOCK) return;
  try {
    const j = await ask("GET", "/api/places");
    set("placeKinds", j.kinds);
    set("placeGroups", j.groups || {});
    set("placeEditable", !!j.editable);
    // A places file medbot cannot read: it started with no places, and says so here, once, as well as in the menu.
    if (j.error && j.error !== state.placeError) say("The places file cannot be read: medbot started with no places. " + j.error, "warn");
    set("placeError", j.error || null);
    set("places", j.places);
    if (state.placeSelected && !j.places.some((p) => p.id === state.placeSelected)) set("placeSelected", null);
  } catch (e) {
    say("Could not load the places: " + e.message, "warn");
  }
}

export async function startPlaces() {
  if (MOCK) {
    set("placeKinds", MOCK_KINDS);
    set("placeGroups", { equipment: "Emergency equipment", way: "Ways out and in" });
    set("placeEditable", true);
    set("places", []);
  } else await load();
  // Another tab added, changed or removed one: its line in the mission log says so.
  let seen = state.events.length ? state.events[state.events.length - 1].seq : 0;
  on("events", (events) => {
    const fresh = events.filter((e) => e.seq > seen);
    if (events.length) seen = Math.max(seen, events[events.length - 1].seq);
    if (fresh.some((e) => String(e.kind).startsWith("place."))) load();
  });
  // A new map from the phone has its own places.
  let mapName = state.map && state.map.name;
  on("map", (m) => { if (m && m.name !== mapName) { mapName = m.name; set("placeSelected", null); load(); } });
  on("places", () => askNearest(true));
  on("selected", () => askNearest(true));
  on("twin", () => askNearest(false));
  on("odom", () => askNearest(false));
  on("walk", () => askNearest(false));
  askNearest(true);
}

// --- changes --------------------------------------------------------------------------------

function put(place) {
  const next = state.places.slice(), at = next.findIndex((p) => p.id === place.id);
  if (at < 0) next.push(place);
  else next[at] = place;
  set("places", next);
}
function mockLog(kind, place, more = {}) {
  set("events", state.events.concat({ seq: 1e9 + ++mockSeq, ts: new Date().toISOString(), kind, data: { id: place.id, kind: place.kind, name: place.name, x: place.x, y: place.y, ...more, by: "operator" } }));
}

// Each resolves to the place (removePlace: to true), or to null (false) after a `say` that tells why.
export async function addPlace({ kind, x, y, name }) {
  try {
    let place;
    if (MOCK) {
      place = { id: "p" + ++mockSeq, kind, name: name || labelOf(kind), x, y, note: "", source: "operator" };
      mockLog("place.added", place);
    } else place = await ask("POST", "/api/places", name ? { kind, x, y, name } : { kind, x, y });
    put(place);
    return place;
  } catch (e) {
    say("Could not add the place: " + e.message, "warn");
    return null;
  }
}

export async function changePlace(id, patch) {
  try {
    let place;
    if (MOCK) {
      const was = state.places.find((p) => p.id === id);
      place = { ...was, ...patch, ...("x" in patch || "y" in patch ? { source: "operator" } : {}) };
      mockLog("place.changed", place, { changed: patch });
    } else place = await ask("PATCH", "/api/places/" + encodeURIComponent(id), patch);
    put(place);
    return place;
  } catch (e) {
    say("Could not change the place: " + e.message, "warn");
    return null;
  }
}

export async function removePlace(id) {
  try {
    const was = state.places.find((p) => p.id === id);
    if (MOCK) { if (was) mockLog("place.removed", was); }
    else await ask("DELETE", "/api/places/" + encodeURIComponent(id));
    set("places", state.places.filter((p) => p.id !== id));
    if (state.placeSelected === id) set("placeSelected", null);
    return true;
  } catch (e) {
    say("Could not remove the place: " + e.message, "warn");
    return false;
  }
}

export function selectPlace(id) { set("placeSelected", id ?? null); }
export function showNearest(key) { set("nearestShown", key ?? null); }
export function setLayerPlaces(on_) { set("layers", { ...state.layers, places: !!on_ }); }

// "Add place": the next click on the floor is the new place. "Move": the next click is where the place goes.
export function setAdding(adding) { set("placeAdding", adding ?? null); }

// main.js asks this first on every click on the floor. True: the click was a place's, not a walk.
export function placeTakesClick(x, y) {
  const a = state.placeAdding;
  if (!a) return false;
  if (a.move) {
    setAdding(null);
    changePlace(a.move, { x, y });
  } else {
    setAdding(null);
    emit("place-drop", { kind: a.kind, x, y, clientX: lastPointer.x, clientY: lastPointer.y });
  }
  return true;
}
// Where the pointer was let go last: the name box opens there.
const lastPointer = { x: innerWidth / 2, y: innerHeight / 2 };
addEventListener("pointerup", (e) => { lastPointer.x = e.clientX; lastPointer.y = e.clientY; }, { capture: true });
addEventListener("keydown", (e) => { if (e.key === "Escape" && state.placeAdding) setAdding(null); });

// --- the nearest way out and AED ------------------------------------------------------------

// Where to ask from: the selected person tag, else Cerber (the twin, or the real robot on the map).
export function nearestFrom() {
  const tag = state.selected && state.incidents.find((i) => i.id === state.selected);
  if (tag && PERSON.has(tag.type)) return { x: tag.x, y: tag.y, name: tag.name, person: true };
  const pose = isReal() ? (state.odom && robotPose(state.odom)) || (state.walk && state.walk.pose) : state.twin && state.twin.pose;
  if (!pose || !Number.isFinite(pose.x) || !Number.isFinite(pose.y)) return null;
  return { x: pose.x, y: pose.y, name: isReal() ? "Cerber" : "Simulated Cerber", person: false };
}

let asking = false, again = false, askedAt = 0, askedFrom = null, timer = 0;
// Asked by itself (now = false) as Cerber moves, about once a second; with the real robot only when the operator
// asks (now = true: a person tag selected, a place changed, "Ask again"). A search must never compete with driving.
export async function askNearest(now) {
  if (!now && isReal()) return;
  const from = nearestFrom();
  if (!from) { if (state.nearest) set("nearest", null); return; }
  const moved = !askedFrom || from.name !== askedFrom.name || Math.hypot(from.x - askedFrom.x, from.y - askedFrom.y) > MOVED_M;
  if (!now && !moved) return;
  if (asking) { again = true; return; }
  const wait = ASK_MS - (performance.now() - askedAt);
  if (!now && wait > 0) { clearTimeout(timer); timer = setTimeout(() => askNearest(false), wait); return; }
  asking = true;
  askedAt = performance.now();
  askedFrom = from;
  try {
    const old = state.nearest || {};
    const answers = await Promise.all(NEAREST.map((n) => nearestOf(n.kinds, from, old[n.key])));
    const out = { from };
    NEAREST.forEach((n, i) => { out[n.key] = answers[i]; });
    set("nearest", out);
    // The planner was busy: an older line stays, greyed. Asked again in a moment (by itself in the simulation only).
    if (answers.some((a) => a && a.stale) && !isReal()) { clearTimeout(timer); timer = setTimeout(() => askNearest(true), RETRY_MS); }
  } catch { /* the next move asks again */ }
  asking = false;
  if (again) { again = false; askNearest(true); }
}

async function nearestOf(kinds, from, old) {
  if (!MOCK) {
    const r = await fetch("/api/places/nearest?kinds=" + kinds.join(",") + "&x=" + from.x.toFixed(3) + "&y=" + from.y.toFixed(3));
    if (r.status === 503) {
      // A search is under way (or took too long): keep the line we had, marked old. Not an error.
      let why = "a path search is under way";
      try { why = (await r.json()).detail || why; } catch { /* no JSON */ }
      return old ? { ...old, stale: true, reason: why } : { place: null, path_m: null, path: [], by: null, stale: true, reason: why };
    }
    if (!r.ok) throw new Error("/api/places/nearest answered " + r.status);
    return r.json();
  }
  // The mock has no planner: a straight line, and it says so.
  let best = null;
  for (const p of state.places) {
    if (!kinds.includes(p.kind)) continue;
    const d = Math.hypot(p.x - from.x, p.y - from.y);
    if (!best || d < best.path_m) best = { place: p, path_m: d, path: [[from.x, from.y], [p.x, p.y]], by: "straight", reason: "the mock has no planner" };
  }
  return best || { place: null, path_m: null, path: [], by: null, reason: "none on this map" };
}
