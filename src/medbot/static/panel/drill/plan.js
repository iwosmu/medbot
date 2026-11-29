// The drill's own planner for people (docs/drill.md): the way out on the drill's coarse grid, around cells of
// thick smoke. Pure: no DOM, no network, so the worker runs it and node's tests run it. The server's planner and
// /api/places are not touched: this is a picture of a drill, not a plan the robot follows.
//
// A grid is { w, h, cell, x0, y0, free }: w x h cells of `cell` metres, row 0 at the bottom (the map's y grows
// up the rows), the lower-left corner of cell (0, 0) at (x0, y0) in the map's frame, free[r * w + c] 1 for floor.

export const SNAP_M = 2;   // a start or an exit up to this far from free floor is joined to it (exits sit on walls)
export const LEAVE_M = 3;  // ASSUMED: someone already in smoke may walk this far through it to reach clear air
const SQRT2 = Math.SQRT2;

export const cellOf = (g, x, y) => {
  const c = Math.floor((x - g.x0) / g.cell), r = Math.floor((y - g.y0) / g.cell);
  return c >= 0 && r >= 0 && c < g.w && r < g.h ? r * g.w + c : -1;
};
export const centreOf = (g, i) => [g.x0 + ((i % g.w) + 0.5) * g.cell, g.y0 + (Math.floor(i / g.w) + 0.5) * g.cell];

// The free cell nearest to (x, y) within max metres, or -1. ok(i) can refuse a cell.
export function nearestFree(g, x, y, max = SNAP_M, ok = () => true) {
  const at = cellOf(g, x, y);
  if (at >= 0 && g.free[at] && ok(at)) return at;
  const c0 = Math.floor((x - g.x0) / g.cell), r0 = Math.floor((y - g.y0) / g.cell), n = Math.ceil(max / g.cell);
  let best = -1, bestD = max;
  for (let r = Math.max(0, r0 - n); r <= Math.min(g.h - 1, r0 + n); r++) {
    for (let c = Math.max(0, c0 - n); c <= Math.min(g.w - 1, c0 + n); c++) {
      const i = r * g.w + c;
      if (!g.free[i] || !ok(i)) continue;
      const [cx, cy] = centreOf(g, i), d = Math.hypot(cx - x, cy - y);
      if (d <= bestD) { bestD = d; best = i; }
    }
  }
  return best;
}

// A binary heap of cell indices by cost, for Dijkstra.
export class Heap {
  constructor() { this.items = []; this.keys = []; }
  get size() { return this.items.length; }
  push(item, key) {
    const a = this.items, k = this.keys;
    let i = a.length;
    a.push(item); k.push(key);
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (k[p] <= key) break;
      a[i] = a[p]; k[i] = k[p]; i = p;
    }
    a[i] = item; k[i] = key;
  }
  // The cheapest item; its cost is in this.key after.
  pop() {
    const a = this.items, k = this.keys, top = a[0];
    this.key = k[0];
    const last = a.pop(), lastKey = k.pop();
    if (a.length) {
      let i = 0;
      for (;;) {
        let m = 2 * i + 1;
        if (m >= a.length) break;
        if (m + 1 < a.length && k[m + 1] < k[m]) m++;
        if (k[m] >= lastKey) break;
        a[i] = a[m]; k[i] = k[m]; i = m;
      }
      a[i] = last; k[i] = lastKey;
    }
    return top;
  }
}

// Metres from `start` to every cell it reaches over free cells that pass(i), 8 ways, never across a corner.
// Returns { dist: Float64Array (Infinity where not reached), from: Int32Array (the cell before, -1) }.
// Float64: a float32 cost rounded up would look improvable for ever, and the heap would never empty.
export function distances(g, start, pass = () => true) {
  return distancesFrom(g, start < 0 ? [] : [[start, 0]], pass);
}

// The same from many starts at once: seeds [[cell, metres it starts with], ...]. Each cell gets the metres to the
// nearest seed by walking (the panel's "Ways out" field, evac/field.js). One seed at 0 is distances() above.
export function distancesFrom(g, seeds, pass = () => true) {
  const n = g.w * g.h, dist = new Float64Array(n).fill(Infinity), from = new Int32Array(n).fill(-1);
  const heap = new Heap();
  for (const [start, d0] of seeds) {
    if (start < 0 || !(d0 < dist[start])) continue;
    dist[start] = d0;
    heap.push(start, d0);
  }
  if (!heap.size) return { dist, from };
  const ok = (i) => g.free[i] && pass(i);
  while (heap.size) {
    const i = heap.pop(), d = dist[i], c = i % g.w, r = (i - c) / g.w;
    if (heap.key > d) continue; // an old entry: the cell was reached cheaper since
    for (let dr = -1; dr <= 1; dr++) {
      for (let dc = -1; dc <= 1; dc++) {
        if (!dr && !dc) continue;
        const cc = c + dc, rr = r + dr;
        if (cc < 0 || rr < 0 || cc >= g.w || rr >= g.h) continue;
        const j = rr * g.w + cc;
        if (!ok(j)) continue;
        if (dr && dc && (!ok(r * g.w + cc) || !ok(rr * g.w + c))) continue; // a diagonal step needs both sides free
        const nd = d + (dr && dc ? SQRT2 : 1) * g.cell;
        if (nd < dist[j]) { dist[j] = nd; from[j] = i; heap.push(j, nd); }
      }
    }
  }
  return { dist, from };
}

function pathTo(g, field, end) {
  const out = [];
  for (let i = end; i >= 0; i = field.from[i]) out.push(centreOf(g, i));
  return out.reverse();
}

// The way out from (from.x, from.y) to the nearest exit, twice: as usual (smoke or not), and clear (closed[i] 1
// is a cell of thick smoke, closed for people). Exits: [{ id, x, y, ... }].
//   usual   { exit, path, length_m, smoky } or null: the shortest way, and whether it goes through smoke
//   clear   { exit, path, length_m } or null: the shortest way that stays out of the smoke; null: no clear way
//   closedExits  the ids of the exits that can be reached as usual but not through clear air
export function planWay(g, closed, from, exits) {  const start = nearestFree(g, from.x, from.y);
  const empty = { usual: null, clear: null, closedExits: [], start };
  if (start < 0 || !exits.length) return empty;
  const smoke = (i) => !!(closed && closed[i]);
  const usualField = distances(g, start);
  // Clear air only; a start in smoke may walk out of it, LEAVE_M at most.
  const clearField = closed ? distances(g, start, (i) => !smoke(i) || usualField.dist[i] <= LEAVE_M) : usualField;
  let usual = null, clear = null;
  const closedExits = [];
  for (const exit of exits) {
    const end = nearestFree(g, exit.x, exit.y);
    if (end < 0) continue;
    const du = usualField.dist[end], dc = clearField ? clearField.dist[end] : Infinity;
    if (Number.isFinite(du) && (!usual || du < usual.raw)) usual = { exit, raw: du, end };
    if (Number.isFinite(dc) && (!clear || dc < clear.raw)) clear = { exit, raw: dc, end };
    if (Number.isFinite(du) && !Number.isFinite(dc)) closedExits.push(exit.id);
  }
  const finish = (best, field) => {
    if (!best) return null;
    const p = pathTo(g, field, best.end);
    // The first and last pieces join the person and the exit to their cells, as the server joins a place to its floor.
    if (p.length) { p[0] = [from.x, from.y]; p.push([best.exit.x, best.exit.y]); }
    let length = 0;
    for (let i = 1; i < p.length; i++) length += Math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]);
    return { exit: best.exit, path: p, length_m: length, end: best.end };
  };
  const u = finish(usual, usualField), c = clearField ? finish(clear, clearField) : null;
  if (u) {
    // Through smoke: any cell of the usual way is closed.
    let smoky = false;
    for (let i = u.end; i >= 0 && !smoky; i = usualField.from[i]) smoky = smoke(i);
    u.smoky = smoky;
  }
  return { usual: u, clear: c, closedExits, start };
}

// The way out as the animated paths draw it (scene/fx/paths.js reads state.drillRoute): the clear way when there
// is one, and whether the usual way is in smoke; else the usual way, marked "no clear way".
export function drillRoute(plan) {
  const u = plan.usual, c = plan.clear;
  if (!u && !c) return null;
  const best = c || u;
  return {
    place: { id: best.exit.id, kind: best.exit.kind || "exit", name: best.exit.name || "Exit", x: best.exit.x, y: best.exit.y },
    path: best.path, path_m: best.length_m, by: "path", guessed: false,
    smoky: !!(c && u && u.smoky), closed: !c, closedExits: plan.closedExits.slice(),
  };
}
