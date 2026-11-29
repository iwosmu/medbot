// "Ways out" in the page (docs/places.md): the arrows of an evacuation plan on the floor, toward the nearest exit
// by walking, from everywhere on the floor. Only places of kind `exit` count: a way in for rescuers, stairs and
// elevators are not a way out. The work is done in a worker (worker.js, field.js); this part gives it the floor
// and the exits, and writes what came back:
//
//   state.evac         {arrows: Float32Array [x, y, dx, dy, ...], flow: {points, lengths} (field.js flowLines), exits, ms,
//                      cells, map} or null; the event "evac"
//   state.layers.evac  the switch "Ways out": there, on at the start, while the map has an exit; else not there
//
// For the current floor only: the scene draws the flow with the rest of that floor (scene/fx/evac.js). Asked again
// when the floor changes (another map, a floor switch: once that floor's places came) and when an exit is added,
// moved or removed (EXITS_MS after the last change). The floor from the plan, not scanned, is floor here too: it asks
// /api/map/plan-floor itself, for the map it works on. A picture: nothing here plans a walk, moves the robot or
// writes anything.

import { state, on, emit } from "../state.js";
import { serve } from "./worker.js";

const EXITS_MS = 250;    // exits that change in a burst (another tab, a drag) are worked out once
const PLACES_MS = 2000;  // another map: wait this long at most for its places before working on what there is
state.evac = null;

function set(name, value) {
  state[name] = value;
  emit(name, value);
}

const exitsOf = () => state.places.filter((p) => p.kind === "exit" && Number.isFinite(p.x) && Number.isFinite(p.y)).map((p) => ({ x: p.x, y: p.y }));

// The switch is there while the map has an exit, on when it comes; the operator's choice is kept while it stays.
function showLayer(has) {
  const there = "evac" in state.layers;
  if (has && !there) set("layers", { ...state.layers, evac: true });
  if (!has && there) {
    const { evac: _, ...rest } = state.layers;
    set("layers", rest);
  }
}

function makeWorker() {
  try {
    return new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
  } catch (e) {
    // No module workers here: the same code in the page, a little later than asked.
    console.warn("evac: no worker, the arrows are worked out in the page", e);
    const page = { onmessage: null, postMessage: (data) => setTimeout(() => there.onmessage && there.onmessage({ data }), 0), terminate() {} };
    const there = { onmessage: null, postMessage: (data) => setTimeout(() => page.onmessage && page.onmessage({ data }), 0) };
    serve(there);
    return page;
  }
}

async function bytes(address, signal) {
  const r = await fetch(address, { signal });
  if (!r.ok) throw new Error(address + " answered " + r.status);
  return r.arrayBuffer();
}

// The plan floor's facts for the map medbot has now, or null (none, a map made in the page, medbot restarts).
async function planFloorFacts(m) {
  if (typeof m.cells !== "string" || !m.cells.startsWith("/")) return null;
  try {
    const r = await fetch("/api/map/plan-floor", { signal: m.signal });
    return r.ok ? (await r.json()).plan_floor || null : null;
  } catch {
    return null;
  }
}

export function startEvac() {
  let worker = null, gridKey = null, gridFor = null, loading = null, asked = 0, timer = 0, exitsKey = "";
  let planRev = 0, planUsed = null;   // planRev grows when the plan floor changed under the same map
  let mapName = state.map && state.map.name, placesWait = 0;

  // The floor's key: the map, and how often its plan floor changed.
  const floorKey = () => {
    const m = state.map;
    return m ? [m.name, m.version, m.cells, planRev].join("|") : null;
  };

  // The worker has this floor's grid, or is sent it now.
  async function floorReady() {
    const key = floorKey();
    if (!key) return null;
    if (gridKey === key) return key;
    if (loading && gridFor === key) return loading;
    gridFor = key;
    const m = state.map;
    loading = (async () => {
      const [cells, f] = await Promise.all([bytes(m.cells, m.signal), planFloorFacts(m)]);
      const plan = f ? await bytes(f.cells, m.signal).catch(() => null) : null;
      if (floorKey() !== key) return null; // another floor came meanwhile
      if (cells.byteLength !== m.width * m.height) throw new Error("the cells do not fit the map");
      const planOk = plan && plan.byteLength === cells.byteLength ? plan : null;
      planUsed = planOk ? f.version : null;
      worker ??= makeWorker();
      worker.onmessage = (e) => onWorker(e.data);
      worker.onerror = (e) => console.error("evac: the worker stopped", e.message || e);
      worker.postMessage({ t: "grid", key, map: { width: m.width, height: m.height, resolution: m.resolution, origin: m.origin }, cells, plan: planOk }, [cells, ...(planOk ? [planOk] : [])]);
      gridKey = key;
      return key;
    })().catch((e) => {
      if (floorKey() === key && !m.signal?.aborted) console.warn("evac: the floor did not load", e);
      return null;
    }).finally(() => { if (gridFor === key) loading = null; });
    return loading;
  }

  async function work() {
    if (placesWait) return; // another map: its places first
    const exits = exitsOf();
    showLayer(exits.length > 0);
    if (!exits.length || !state.map) { asked++; if (state.evac) set("evac", null); return; }
    const key = await floorReady();
    if (!key || key !== floorKey() || placesWait) return;
    worker.postMessage({ t: "exits", id: ++asked, key, exits });
  }

  function onWorker(m) {
    if (m.id !== asked) return; // an answer to a question no longer asked
    if (m.t === "failed") { console.warn("evac: " + m.why); return; }
    if (m.t === "arrows" && m.key === floorKey()) set("evac", { arrows: m.arrows, flow: m.flow, exits: m.exits, ms: m.ms, cells: m.cells, map: state.map });
  }

  const soon = (ms = 0) => { clearTimeout(timer); timer = setTimeout(work, ms); };
  const placesCame = () => {
    clearTimeout(placesWait);
    placesWait = 0;
    exitsKey = JSON.stringify(exitsOf());
    soon();
  };
  on("map", (m) => {
    // Another floor: the old arrows go at once; the new ones come once its places came (places.js asks for them).
    asked++;
    if (state.evac) set("evac", null);
    const name = m && m.name;
    if (name !== mapName) {
      mapName = name;
      clearTimeout(timer);
      clearTimeout(placesWait);
      placesWait = setTimeout(placesCame, PLACES_MS);
      return;
    }
    soon();
  });
  // The plan floor of this map changed (planfloor.js asks again with each map; the same version changes nothing).
  on("planFloor", (f) => {
    const v = f ? f.version : null;
    if (gridKey && v !== planUsed && !(v === null && planUsed === null)) { planRev++; soon(); }
  });
  on("places", () => {
    if (placesWait) return placesCame();
    const key = JSON.stringify(exitsOf());
    if (key === exitsKey) return; // an AED moved: the way out is the same
    exitsKey = key;
    soon(EXITS_MS);
  });
  exitsKey = JSON.stringify(exitsOf());
  soon();
}
