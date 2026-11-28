// The rooms and zones of the floor (src/medbot/areas.py, docs/places.md): read once for each map from
// /api/areas, read only. With areas, the Layers menu gets the switch "Rooms", on at the start; without, no switch.
//
// areaAt(x, y) names where a point is, as the server's Areas.at does: the smallest area that holds it, a point on
// an edge counting as in. The menu and the scene use it for "Injured person 1 · in Kitchen".
// Information only: an area never changes what the robot may do. Names come from a file: shown as text only.

import { state, emit, on } from "./state.js";

const MOCK = new URLSearchParams(location.search).has("mock");

function set(name, value) {
  state[name] = value;
  emit(name, value);
}

// --- geometry, as medbot/areas.py --------------------------------------------------------------

function onSegment(x, y, [x0, y0], [x1, y1]) {
  const eps = 1e-6;
  if (Math.abs((x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)) > eps * Math.max(1, Math.hypot(x1 - x0, y1 - y0))) return false;
  return Math.min(x0, x1) - eps <= x && x <= Math.max(x0, x1) + eps && Math.min(y0, y1) - eps <= y && y <= Math.max(y0, y1) + eps;
}

export function inside(polygon, x, y) {
  let inside_ = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const a = polygon[j], b = polygon[i];
    if (onSegment(x, y, a, b)) return true;
    if ((a[1] > y) !== (b[1] > y) && x < a[0] + ((y - a[1]) * (b[0] - a[0])) / (b[1] - a[1])) inside_ = !inside_;
  }
  return inside_;
}

export function areaAt(x, y) {
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  let best = null;
  for (const a of state.areas) if ((!best || a.area_m2 < best.area_m2) && inside(a.polygon, x, y)) best = a;
  return best;
}

// " · in Kitchen", or "" outside every area (and with the Rooms layer off: the operator hid them).
export function inWords(x, y, sep = " · ") {
  if (state.layers.areas === false) return "";
  const a = areaAt(x, y);
  return a ? sep + "in " + a.name : "";
}

export const SOURCE = { plan: "from the plan, not checked", scan: "from a scan, not checked", operator: "put by the operator" };

export function selectArea(id) {
  set("areaSelected", id);
}

// --- loading ---------------------------------------------------------------------------------

function use(areas, kinds, madeFrom) {
  const had = "areas" in state.layers;
  set("areaKinds", kinds);
  set("areasMadeFrom", madeFrom || "");
  if (state.areaSelected && !areas.some((a) => a.id === state.areaSelected)) set("areaSelected", null);
  set("areas", areas);
  if (areas.length && !had) set("layers", { ...state.layers, areas: true });
  if (!areas.length && had) {
    const { areas: _, ...rest } = state.layers;
    set("layers", rest);
  }
}

let asked = 0;
async function load() {
  const ask = ++asked;
  let got = { areas: [], kinds: [] };
  if (!MOCK && state.map) {
    try {
      const r = await fetch("/api/areas");
      if (r.ok) got = await r.json();
    } catch { /* medbot restarts: the next map asks again */ }
  }
  if (ask === asked) use(Array.isArray(got.areas) ? got.areas : [], Array.isArray(got.kinds) ? got.kinds : [], got.made_from);
}

export function startAreas() {
  let version = state.map && state.map.version;
  on("map", (m) => {
    const v = m && m.version;
    if (v === version) return;
    version = v;
    load();
  });
  return load();
}
