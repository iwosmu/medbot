// The fire drill's model (docs/drill.md): a fire, its smoke and heat, smoke detectors, sprinkler heads and the
// building's alarm, on a coarse grid made from the map the panel has. Pure: no DOM, no network, the same run
// for the same seed. The worker (worker.js) runs it; node's tests run it (tests/drill.test.mjs).
//
// It is a picture of how these systems behave, made to be read at a glance. It is not a fire model to plan a
// building with: every number below is named, and ASSUMED where it is one. The detector and head layouts are
// made up by a rule (a square grid over the floor), not taken from any fire plan.

import { Heap, cellOf, centreOf, nearestFree } from "./plan.js";

// --- the numbers -----------------------------------------------------------------------------------
export const CELL_M = 0.4;              // ASSUMED: the drill's grid, cells of 0.4 m (walls block, doors and gaps of 0.8 m or more pass)
export const CEILING_M = 2.6;           // ASSUMED: the ceiling's height (the scan reaches about 2.6 m)
export const LAYER_M = 1.0;             // ASSUMED: how deep the hot smoky layer under the ceiling is
export const T_AMBIENT_C = 20;          // ASSUMED: the air before the fire
export const ALPHA_KW_S2 = 0.01172;     // ASSUMED: a t-squared fire of "medium" growth: Q = alpha t^2, 1055 kW at 300 s (NFPA 72)
export const Q_MAX_KW = 2500;           // ASSUMED: the fire grows no bigger than this (its fuel, its air)
export const DECAY_TAU_S = 90;          // ASSUMED: a fire under an open head loses its heat as exp(-t / 90 s)
export const CONVECTIVE = 0.7;          // ASSUMED: the share of the fire's heat that goes into the hot gas
export const SMOKE_PER_KJ = 0.0095;     // ASSUMED: optical density x m^3 of smoke for each kJ (soot yield 0.05, 8.7 m^2/g, 20 MJ/kg)
export const D_SMOKE_M2_S = 0.35;       // ASSUMED: how fast smoke and heat mix along the layer
export const SMOKE_LEAK_S = 0.0015;     // ASSUMED: the share of the smoke that leaks out of the building each second
export const HEAT_LOSS_S = 0.015;       // ASSUMED: the share of the layer's heat that goes into walls and ceiling each second
export const SPRAY_COOL_S = 0.2;        // ASSUMED: and under an open head, this much more
export const SOURCE_R_M = 0.6;          // the plume meets the ceiling over this radius
export const JET_R_M = 12;              // the ceiling jet (Alpert) is used this far from the fire, by the way round walls
export const HEAD_SPACING_M = 3.5;      // ASSUMED: sprinkler heads on a square grid this far apart (a made-up layout)
export const DETECTOR_SPACING_M = 7.5;  // ASSUMED: smoke detectors on a square grid this far apart (a made-up layout)
export const BULB_C = 68;               // the usual glass bulb: a head opens when the gas at it passes 68 °C
export const BULB_SPREAD_C = 1.5;       // ASSUMED: bulbs differ by up to this much (from the seed)
export const SPRAY_R_M = 2.5;           // ASSUMED: one open head wets and covers this far round it (about its share of the grid)
export const DETECTOR_OD = 0.1;         // ASSUMED: a detector trips at this optical density per metre of smoke
export const DETECTOR_SPREAD = 0.1;     // ASSUMED: detectors differ by up to 10 % (from the seed)
export const CLOSED_OD = 0.25;          // ASSUMED: smoke this thick (one can see about 5 m) closes the floor under it for people
export const ALARM_DELAY_S = 10;        // ASSUMED: the building's alarm sounds this long after the first detector
export const DURATION_S = 600;          // a drill shows ten minutes
export const KEY_S = 10;                // the worker keeps the whole state every 10 s of the drill, to scrub the time line
export const OD_FULL = 0.5;             // a frame's smoke byte 255 is this optical density per metre, or more
export const HEAT_FULL_C = 300;         // a frame's heat byte 255 is this many degrees over the air, or more

const HEAT_CAP_KJ_K = 1.2;              // the air's heat capacity, kJ for each m^3 and kelvin
const STEP_S = 0.25;                    // the longest step; shorter when the grid is fine (the mixing must stay stable)

// --- a grid from the map ------------------------------------------------------------------------------
// map: /api/map's {width, height, resolution, origin}; cells: its bytes (2 in the way, 1 free, else not seen;
// the top row first); walkable: /api/twin/walkable's bytes (0 not allowed, 1 or 2 allowed: the twin's closed map,
// for the robot's radius), or null. A coarse cell is floor when any of its cells is allowed; without the mask,
// when none of its cells is in the way and half of them are seen free.
export function gridFromMap(map, cells, walkable = null, cellM = CELL_M) {
  const W = map.width, H = map.height, res = map.resolution;
  const k = Math.max(1, Math.round(cellM / res)), w = Math.ceil(W / k), h = Math.ceil(H / k);
  const free = new Uint8Array(w * h);
  for (let r = 0; r < h; r++) {
    for (let c = 0; c < w; c++) {
      let any = 0, blocked = 0, seen = 0, all = 0;
      for (let fr = H - 1 - r * k; fr > H - 1 - (r + 1) * k && fr >= 0; fr--) {
        for (let fc = c * k; fc < Math.min(W, (c + 1) * k); fc++) {
          const i = fr * W + fc;
          all++;
          if (walkable) { if (walkable[i] >= 1) any = 1; }
          else if (cells[i] === 2) blocked = 1;
          else if (cells[i] === 1) seen++;
        }
      }
      free[r * w + c] = walkable ? any : !blocked && seen * 2 >= all ? 1 : 0;
    }
  }
  return { w, h, cell: k * res, x0: map.origin[0], y0: map.origin[1], free };
}

// A grid from rows of text, for tests: "#" a wall, anything else floor. The first row is the top.
export function gridFromRows(rows, cell = CELL_M, x0 = 0, y0 = 0) {
  const h = rows.length, w = rows[0].length, free = new Uint8Array(w * h);
  rows.forEach((row, i) => { for (let c = 0; c < w; c++) free[(h - 1 - i) * w + c] = row[c] === "#" ? 0 : 1; });
  return { w, h, cell, x0, y0, free };
}

// --- small pieces -----------------------------------------------------------------------------------
// A seeded random number generator (mulberry32): the same seed, the same run.
export function random(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// The gas under the ceiling near a fire of q kW, r metres away (Alpert's ceiling jet), in degrees over the air.
export function jetRise(q, r, ceiling = CEILING_M) {
  if (q <= 0) return 0;
  const rr = Math.max(r, 0.01);
  return rr / ceiling <= 0.18 ? (16.9 * Math.pow(q, 2 / 3)) / Math.pow(ceiling, 5 / 3) : (5.38 * Math.pow(q / rr, 2 / 3)) / ceiling;
}

// Points on a square grid over the floor, `spacing` apart, each put on the free cell nearest its grid point
// (within a third of the spacing): the made-up layout of detectors or heads. The same for every fire.
export function layout(g, spacing) {
  let c0 = g.w, r0 = g.h, c1 = -1, r1 = -1;
  for (let i = 0; i < g.free.length; i++) {
    if (!g.free[i]) continue;
    const c = i % g.w, r = (i - c) / g.w;
    if (c < c0) c0 = c; if (c > c1) c1 = c; if (r < r0) r0 = r; if (r > r1) r1 = r;
  }
  const out = [];
  if (c1 < 0) return out;
  const xa = g.x0 + c0 * g.cell, ya = g.y0 + r0 * g.cell, xb = g.x0 + (c1 + 1) * g.cell, yb = g.y0 + (r1 + 1) * g.cell;
  for (let y = ya + spacing / 2; y < yb; y += spacing) {
    for (let x = xa + spacing / 2; x < xb; x += spacing) {
      const i = nearestFree(g, x, y, spacing / 3);
      if (i < 0 || out.some((p) => p.cell === i)) continue;
      const [cx, cy] = centreOf(g, i);
      out.push({ id: out.length + 1, x: cx, y: cy, cell: i });
    }
  }
  return out;
}

// --- the drill ----------------------------------------------------------------------------------------
// opts: { grid, fire: {x, y}, seed, places: [{id, kind, x, y, name}] }. Throws when there is no floor at the fire.
export function createDrill({ grid: g, fire, seed = 1, places = [] }) {
  const rand = random(seed);
  const n = g.w * g.h, cell2 = g.cell * g.cell, cellVol = cell2 * LAYER_M, heatCap = HEAT_CAP_KJ_K * cellVol;
  const fireCell = nearestFree(g, fire.x, fire.y, 1.5);
  if (fireCell < 0) throw new Error("no floor there: click inside the building");
  const [fx, fy] = centreOf(g, fireCell);

  // The floor the fire's smoke can reach: its connected cells. Smoke and heat move only between these.
  const inside = new Uint8Array(n), ids = [];
  inside[fireCell] = 1;
  for (let q = [fireCell]; q.length; ) {
    const i = q.pop();
    ids.push(i);
    const c = i % g.w, r = (i - c) / g.w;
    for (const [dc, dr] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
      const cc = c + dc, rr = r + dr, j = rr * g.w + cc;
      if (cc < 0 || rr < 0 || cc >= g.w || rr >= g.h || inside[j] || !g.free[j]) continue;
      inside[j] = 1;
      q.push(j);
    }
  }
  ids.sort((a, b) => a - b);
  const cellIds = Int32Array.from(ids);
  // Each pair of side-by-side cells once: what flows between them is taken from one and given to the other.
  const pairs = [];
  for (const i of ids) {
    const c = i % g.w;
    if (c + 1 < g.w && inside[i + 1]) pairs.push(i, i + 1);
    if (i + g.w < n && inside[i + g.w]) pairs.push(i, i + g.w);
  }
  const edges = Int32Array.from(pairs);
  let bc0 = g.w, br0 = g.h, bc1 = 0, br1 = 0;
  for (const i of ids) { const c = i % g.w, r = (i - c) / g.w; bc0 = Math.min(bc0, c); bc1 = Math.max(bc1, c); br0 = Math.min(br0, r); br1 = Math.max(br1, r); }
  const box = { c0: bc0, r0: br0, w: bc1 - bc0 + 1, h: br1 - br0 + 1 };

  // How far each cell is from the fire, the way round walls: the ceiling jet does not pass a wall.
  const reach = new Float64Array(n).fill(Infinity); // Float64: see distances() in plan.js
  {
    const heap = new Heap();
    reach[fireCell] = 0;
    heap.push(fireCell, 0);
    while (heap.size) {
      const i = heap.pop(), d = reach[i], c = i % g.w, r = (i - c) / g.w;
      if (heap.key > d || d > JET_R_M) continue;
      for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) {
        if (!dr && !dc) continue;
        const cc = c + dc, rr = r + dr, j = rr * g.w + cc;
        if (cc < 0 || rr < 0 || cc >= g.w || rr >= g.h || !inside[j]) continue;
        if (dr && dc && (!inside[r * g.w + cc] || !inside[rr * g.w + c])) continue;
        const nd = d + (dr && dc ? Math.SQRT2 : 1) * g.cell;
        if (nd < reach[j]) { reach[j] = nd; heap.push(j, nd); }
      }
    }
  }
  const sources = ids.filter((i) => reach[i] <= SOURCE_R_M + 1e-6);

  // The made-up layouts, the same for every fire on this map; each part a little different, from the seed.
  const heads = layout(g, HEAD_SPACING_M).map((p) => ({ ...p, bulb: BULB_C + (rand() * 2 - 1) * BULB_SPREAD_C, openAt: null, n: null }));
  const detectors = layout(g, DETECTOR_SPACING_M).map((p) => ({ ...p, limit: DETECTOR_OD * (1 + (rand() * 2 - 1) * DETECTOR_SPREAD), trippedAt: null, n: null }));
  const pick = (...kinds) => places.filter((p) => kinds.includes(p.kind)).map((p) => ({ id: p.id, kind: p.kind, name: p.name, x: p.x, y: p.y }));
  const sounders = pick("fire_alarm"), extinguishers = pick("fire_extinguisher"), exits = pick("exit", "entry");

  const D = D_SMOKE_M2_S;
  const steps = Math.max(1, Math.ceil(STEP_S / Math.min(STEP_S, (0.2 * cell2) / D)));
  const dt = STEP_S / steps;          // so that KEY_S and every frame fall on a step
  const k = (D * dt) / cell2;         // the share that flows across one side in one step (0.2 at most: stable)

  const s = {
    t: 0, step: 0, smoke: new Float32Array(n), heat: new Float32Array(n), wet: new Uint8Array(n),
    controlledAt: null, controlledQ: 0, controlledBy: null, alarmAt: null, opened: 0, tripped: 0,
  };
  const events = [{ t: 0, kind: "fire", text: "Fire starts", x: fx, y: fy }];

  const hrr = (t) => (s.controlledAt != null ? s.controlledQ * Math.exp(-(t - s.controlledAt) / DECAY_TAU_S) : Math.min(Q_MAX_KW, ALPHA_KW_S2 * t * t));
  const gasAt = (i, q) => T_AMBIENT_C + Math.max(Number.isFinite(reach[i]) && reach[i] <= JET_R_M ? jetRise(q, reach[i]) : 0, s.heat[i] / heatCap);

  function one() {
    const t0 = s.t, q = hrr(t0 + dt / 2);
    // The fire puts smoke and heat into the layer over its plume.
    const smokeIn = (SMOKE_PER_KJ * q * dt) / cellVol / sources.length, heatIn = (CONVECTIVE * q * dt) / sources.length;
    for (const i of sources) { s.smoke[i] += smokeIn; s.heat[i] += heatIn; }
    // Smoke and heat mix with the next cell; walls have no side to mix across.
    const sm = s.smoke, ht = s.heat;
    for (let e = 0; e < edges.length; e += 2) {
      const a = edges[e], b = edges[e + 1];
      const fs = k * (sm[a] - sm[b]), fh = k * (ht[a] - ht[b]);
      sm[a] -= fs; sm[b] += fs; ht[a] -= fh; ht[b] += fh;
    }
    const leak = 1 - SMOKE_LEAK_S * dt, loss = 1 - HEAT_LOSS_S * dt, wetLoss = 1 - (HEAT_LOSS_S + SPRAY_COOL_S) * dt;
    for (let x = 0; x < cellIds.length; x++) { const i = cellIds[x]; sm[i] *= leak; ht[i] *= s.wet[i] ? wetLoss : loss; }
    s.t = t0 + dt;
    s.step++;
    const t = s.t, qNow = hrr(t);
    // Detectors: smoke at them over their limit.
    for (const d of detectors) {
      if (d.trippedAt != null || !inside[d.cell] || sm[d.cell] < d.limit) continue;
      d.trippedAt = t;
      d.n = ++s.tripped;
      events.push({ t, kind: "detector", id: d.id, n: d.n, x: d.x, y: d.y, text: "Detector " + d.n + " trips" });
      if (s.alarmAt == null) {
        s.alarmAt = t + ALARM_DELAY_S;
        events.push({ t: s.alarmAt, kind: "alarm", text: "The alarm sounds" });
      }
    }
    // Heads: one by one, each when the gas at it passes its bulb's temperature.
    for (const h of heads) {
      if (h.openAt != null || !inside[h.cell] || gasAt(h.cell, qNow) < h.bulb) continue;
      h.openAt = t;
      h.n = ++s.opened;
      events.push({ t, kind: "head", id: h.id, n: h.n, x: h.x, y: h.y, text: "Head " + h.n + " opens" });
      for (const i of ids) {
        const [cx, cy] = centreOf(g, i);
        if (Math.hypot(cx - h.x, cy - h.y) <= SPRAY_R_M) s.wet[i] = 1;
      }
      // Over the fire: it stops growing, and dies down.
      if (s.controlledAt == null && Math.hypot(fx - h.x, fy - h.y) <= SPRAY_R_M) {
        s.controlledQ = qNow;
        s.controlledAt = t;
        s.controlledBy = h.n;
        events.push({ t, kind: "controlled", n: h.n, text: "The fire stops growing under head " + h.n });
      }
    }
  }

  return {
    grid: g, box, fire: { x: fx, y: fy, cell: fireCell }, heads, detectors, sounders, extinguishers, exits, events, dt, inside,
    get t() { return s.t; },
    get smoke() { return s.smoke; },
    get heat() { return s.heat; },
    get alarmAt() { return s.alarmAt; },
    get controlledAt() { return s.controlledAt; },
    q: () => hrr(s.t),
    gas: (i) => gasAt(i, hrr(s.t)),
    // Forward to time t (never back: load a saved state for that).
    stepTo(t) { while (s.t < t - dt / 2) one(); },
    save: () => ({
      t: s.t, step: s.step, smoke: s.smoke.slice(), heat: s.heat.slice(), wet: s.wet.slice(), controlledAt: s.controlledAt, controlledQ: s.controlledQ,
      controlledBy: s.controlledBy, alarmAt: s.alarmAt, opened: s.opened, tripped: s.tripped,
      heads: heads.map((h) => [h.openAt, h.n]), detectors: detectors.map((d) => [d.trippedAt, d.n]), events: events.length,
    }),
    load(saved) {
      Object.assign(s, { ...saved, smoke: saved.smoke.slice(), heat: saved.heat.slice(), wet: saved.wet.slice() });
      saved.heads.forEach(([openAt, nn], i) => { heads[i].openAt = openAt; heads[i].n = nn; });
      saved.detectors.forEach(([at, nn], i) => { detectors[i].trippedAt = at; detectors[i].n = nn; });
      events.length = saved.events;
    },
    // The cells of thick smoke, closed for people: 1 where closed.
    closed() {
      const out = new Uint8Array(n);
      for (let x = 0; x < cellIds.length; x++) { const i = cellIds[x]; if (s.smoke[i] >= CLOSED_OD) out[i] = 1; }
      return out;
    },
  };
}

// The whole drill, at once: its events, and its state every KEY_S, to play it and to scrub it.
export function runDrill(opts, duration = DURATION_S) {
  const sim = createDrill(opts);
  const keys = [sim.save()];
  for (let t = KEY_S; t <= duration + 1e-9; t += KEY_S) {
    sim.stepTo(t);
    keys.push(sim.save());
  }
  const events = sim.events.slice();
  events.push({ t: duration, kind: "end", text: "The drill ends" });
  events.sort((a, b) => a.t - b.t);
  return { sim, keys, events: events.filter((e) => e.t <= duration) };
}

// "2:10"
export const clock = (t) => Math.floor(t / 60) + ":" + String(Math.floor(t % 60)).padStart(2, "0");
// "detector 1 · 0:41", "head 3 opens · 2:10", "alarm · 0:51": the time line's words for an event.
export function tickWords(e) {
  const what = e.kind === "detector" ? "detector " + e.n : e.kind === "head" ? "head " + e.n + " opens" : e.kind === "alarm" ? "alarm" : e.kind === "controlled" ? "fire held by head " + e.n : e.kind === "fire" ? "fire starts" : e.kind === "end" ? "end" : e.kind;
  return what + " · " + clock(e.t);
}
