// The floor from the building plan, not scanned (src/medbot/panel/planfloor.py, docs/places.md): asked once
// for each map. With a space whose closed map has floor nobody scanned, state.planFloor holds its facts and the
// Layers menu gets the switch "From the plan, not scanned", on at the start. Without it: no layer, no switch.
// Information only: a real walk still plans on the map as scanned. /panel?mock=1 has none.

import { state, emit, on } from "./state.js";

const MOCK = new URLSearchParams(location.search).has("mock");

function set(name, value) {
  state[name] = value;
  emit(name, value);
}

function use(floor) {
  const had = "planFloor" in state.layers;
  set("planFloor", floor);
  if (floor && !had) set("layers", { ...state.layers, planFloor: true });
  if (!floor && had) {
    const { planFloor: _, ...rest } = state.layers;
    set("layers", rest);
  }
}

let asked = 0;
async function load() {
  const ask = ++asked;
  let floor = null;
  if (!MOCK && state.map) {
    try {
      const r = await fetch("/api/map/plan-floor");
      if (r.ok) floor = (await r.json()).plan_floor || null;
    } catch { /* medbot restarts: the next map asks again */ }
  }
  if (ask === asked) use(floor);
}

export function startPlanFloor() {
  let version = state.map && state.map.version;
  on("map", (m) => {
    const v = m && m.version;
    if (v === version && state.planFloor) return;
    version = v;
    load();
  });
  return load();
}

// "about 2,900": two figures are as much as a floor drawn from a plan can claim.
export function about(m2) {
  if (m2 < 100) return Math.round(m2);
  const step = 10 ** (Math.floor(Math.log10(m2)) - 1);
  return Math.round(m2 / step) * step;
}
export const squareMetres = (m2) => Math.round(m2).toLocaleString("en-GB") + " m²";
export const scannedWords = (f) => "Scanned: " + squareMetres(f.scanned_m2) + " of about " + about(f.known_m2).toLocaleString("en-GB") + " m²";
