// The building's floors (src/medbot/floors.py, docs/floors.md): read from /api/floors, one shown at a time.
// With two floors or more the scene gets a floor switch at the edge of the stage and the Stack view
// (scene/floors.js). switchFloor(id) asks medbot to make that floor the panel's map: the map, the twin, the
// tags, the places and the rooms then come again as after a scan from the phone (api.js, "map").
// medbot refuses the switch while the panel shows or drives the real robot; the switch says why.
//
// state.floors: null, or {floors: [...], current: id | null, switch: {allowed, why}, joins: [...]}
// "floors" goes out after each change; "floor-switch" {from, to} the moment a switch is asked for, so the
// scene starts its glide at once, and "floor-switch-failed" {from, to} when medbot refused it.
// Names come from a file: shown as text only.

import { state, emit, on } from "./state.js";

function set(name, value) {
  state[name] = value;
  emit(name, value);
}

// --- geometry: plain functions, for the scene and for tests/floors.test.mjs --------------------------

const RAD = Math.PI / 180;

// A floor's frame in the building's (the first floor's): {x, y, yaw} with yaw in radians.
export const frameOf = (f) => ({ x: f.offset?.x || 0, y: f.offset?.y || 0, yaw: (f.offset?.yaw_deg || 0) * RAD });

// A point of the building's frame in the frame of `ref` ({x, y, yaw}).
export function intoFrame(ref, bx, by) {
  const dx = bx - ref.x, dy = by - ref.y, c = Math.cos(ref.yaw), s = Math.sin(ref.yaw);
  return { x: c * dx + s * dy, y: -s * dx + c * dy };
}

// Where floor f's map frame lies in the frame of `ref`: the turn, and where its origin goes. The plate of a
// floor is drawn with these: three's rotation.y = yaw, position (x, height, -y).
export function placeIn(ref, f) {
  const own = frameOf(f), at = intoFrame(ref, own.x, own.y);
  return { x: at.x, y: at.y, yaw: own.yaw - ref.yaw };
}

// Between two frames: t = 0 gives a, 1 gives b. The turn goes the short way.
export function between(a, b, t) {
  const d = Math.atan2(Math.sin(b.yaw - a.yaw), Math.cos(b.yaw - a.yaw));
  return { x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t, yaw: a.yaw + d * t };
}

// The gap between two levels in the Stack view, in metres: exaggerated, a third of the building's size.
export function gapFor(span) {
  return Math.min(24, Math.max(5, 0.32 * span));
}

// A floor's map, as a box [x0, y0, x1, y1] in its own frame.
export function mapBox(f) {
  const m = f.map, ox = m.origin[0], oy = m.origin[1];
  return [ox, oy, ox + m.width * m.resolution, oy + m.height * m.resolution];
}

// The box of `box` (in floor f's frame) in the frame of `ref`.
export function boxIn(ref, f, box) {
  const p = placeIn(ref, f), c = Math.cos(p.yaw), s = Math.sin(p.yaw);
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const x of [box[0], box[2]]) for (const y of [box[1], box[3]]) {
    const X = p.x + c * x - s * y, Y = p.y + s * x + c * y;
    x0 = Math.min(x0, X); y0 = Math.min(y0, Y); x1 = Math.max(x1, X); y1 = Math.max(y1, Y);
  }
  return [x0, y0, x1, y1];
}

// The floors from the top level down: the order of the switch.
export const topDown = (floors) => floors.slice().sort((a, b) => b.level - a.level);

// --- loading and the switch -------------------------------------------------------------------

const mock = () => typeof location !== "undefined" && new URLSearchParams(location.search).has("mock");

let asked = 0;
async function load() {
  const ask = ++asked;
  let got = null;
  if (!mock()) {
    try {
      const r = await fetch("/api/floors");
      if (r.ok) got = await r.json();
    } catch { /* medbot restarts: the next map asks again */ }
  }
  if (ask !== asked) return;
  set("floors", got && Array.isArray(got.floors) && got.floors.length ? got : null);
}

let busy = false;
export async function switchFloor(id) {
  const f = state.floors;
  if (!f || busy || id === f.current) return false;
  const to = f.floors.find((x) => x.id === id);
  if (!to) return false;
  if (!f.switch.allowed) {
    emit("say", { text: "The floor stays: " + (f.switch.why || "medbot does not switch floors now") + ".", kind: "info" });
    return false;
  }
  busy = true;
  const from = f.current;
  emit("floor-switch", { from, to: id });
  try {
    const r = await fetch("/api/floors/current", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }) });
    let j = null;
    try { j = await r.json(); } catch { /* no JSON in the answer */ }
    if (!r.ok) throw new Error((j && j.detail) || "/api/floors/current answered " + r.status);
    set("floors", j);
    emit("say", { text: "Now on " + to.name + ". Cerber, the tags, the places and the rooms are this floor's.", kind: "info" });
    return true;
  } catch (e) {
    emit("floor-switch-failed", { from, to: id });
    emit("say", { text: "Could not switch to " + to.name + ": " + e.message, kind: "warn" });
    load();
    return false;
  } finally {
    busy = false;
  }
}

export function startFloors() {
  let version = state.map && state.map.version;
  on("map", (m) => {  // another tab switched, or a scan from the phone made a new map: which floor is current now
    const v = m && m.version;
    if (v === version) return;
    version = v;
    load();
  });
  return load();
}
