// "Ways out": the arrows of an evacuation plan, worked out from the map (docs/places.md, "Ways out").
// Pure: no DOM, no network, so the worker runs it and node can run it. A picture for the operator: nothing here
// plans a walk, and the server's planner and /api/places are not asked.
//
// 1. A coarse grid of the floor for people (not for the robot's body): FLOOR_CELL_M cells. A cell is floor when
//    none of its map cells is a wall, and
//      - with a floor from the plan (a closed map: scanned floor + plan floor, anything else is a wall):
//        every one of its map cells is floor, so a thin wall from the plan never leaks;
//      - else (a scan alone: 0 not seen, 1 free, 2 wall): half of its map cells are seen free, as the drill's grid.
// 2. The metres to the nearest exit by walking, from every cell at once: one Dijkstra from all the exits
//    (drill/plan.js distancesFrom, 8 ways, a diagonal is sqrt 2 and never cuts a corner). An exit sits on a wall:
//    it starts from the floor cell nearest to it within SNAP_M, as the drill's way out does.
// 3. Arrows on that floor, about SPACING_M apart: the middle of corridors first, a regular lattice in large
//    rooms, away from the walls where the floor is wide enough. Each points along the way out: down the chain of
//    cells Dijkstra came by, to the farthest cell of it in plain sight within LOOK_M (so it points straight at a
//    door across a room, along a corridor, and turns at a corner).

import { SNAP_M, centreOf, nearestFree, distancesFrom } from "../drill/plan.js";

export const FLOOR_CELL_M = 0.4;   // as the drill's grid: doors and gaps of 0.8 m or more pass
export const SPACING_M = 3.0;      // arrows this far apart: a corridor gets a chain, a large room is not carpeted
export const LOOK_M = 3.2;         // an arrow points at the farthest cell of its way out it can see, this far down it at most
export const NEAR_EXIT_M = 1.0;    // no arrow this close to its exit: the exit's sign says it
const CLEAR_CELLS = 3;             // from the wall (cell centres apart): 3 is about 1 m from its face. More counts the same
const CLEAR_MIN_CELLS = 2;         // an arrow nearer the wall than this only where no other is near (a narrow way)

// map: /api/map's {width, height, resolution, origin}; cells: its bytes (top row first); plan: the plan floor's
// bytes (1 floor from the plan, not scanned) or null.
export function floorGrid(map, cells, plan = null, cellM = FLOOR_CELL_M) {
  const W = map.width, H = map.height, res = map.resolution;
  const k = Math.max(1, Math.round(cellM / res)), w = Math.ceil(W / k), h = Math.ceil(H / k);
  const floor = new Uint16Array(w * h), wall = new Uint16Array(w * h), all = new Uint16Array(w * h);
  for (let fr = 0; fr < H; fr++) {
    const r = Math.floor((H - 1 - fr) / k), base = fr * W, row = r * w;
    for (let fc = 0; fc < W; fc++) {
      const i = base + fc, o = row + ((fc / k) | 0), v = cells[i];
      all[o]++;
      if (v === 2) wall[o]++;
      else if (v === 1 || (plan && plan[i] === 1)) floor[o]++;
    }
  }
  const free = new Uint8Array(w * h);
  for (let i = 0; i < free.length; i++) free[i] = !wall[i] && (plan ? floor[i] === all[i] : floor[i] * 2 >= all[i]) ? 1 : 0;
  return { w, h, cell: k * res, x0: map.origin[0], y0: map.origin[1], free };
}

// Cells to the nearest cell that is not floor (or the grid's edge), centre to centre: a 3-4 chamfer, in cells.
export function clearance(g) {
  const { w, h, free } = g, n = w * h, d = new Float32Array(n), BIG = 1e6;
  for (let i = 0; i < n; i++) d[i] = free[i] ? BIG : 0;
  const at = (c, r) => (c < 0 || r < 0 || c >= w || r >= h ? 0 : d[r * w + c]);
  for (let r = 0; r < h; r++) {
    for (let c = 0; c < w; c++) {
      const i = r * w + c;
      if (!d[i]) continue;
      d[i] = Math.min(d[i], at(c - 1, r) + 3, at(c, r - 1) + 3, at(c - 1, r - 1) + 4, at(c + 1, r - 1) + 4);
    }
  }
  for (let r = h - 1; r >= 0; r--) {
    for (let c = w - 1; c >= 0; c--) {
      const i = r * w + c;
      if (!d[i]) continue;
      d[i] = Math.min(d[i], at(c + 1, r) + 3, at(c, r + 1) + 3, at(c + 1, r + 1) + 4, at(c - 1, r + 1) + 4);
    }
  }
  for (let i = 0; i < n; i++) d[i] /= 3;
  return d;
}

// The metres to the nearest exit from each cell. exits: [{x, y}]. Returns { dist, from, used } (used: how many exits
// reached the floor; an exit with no floor within SNAP_M is left out).
export function exitField(g, exits) {
  const seeds = [];
  for (const e of exits) {
    const i = nearestFree(g, e.x, e.y, SNAP_M);
    if (i < 0) continue;
    const [cx, cy] = centreOf(g, i);
    seeds.push([i, Math.hypot(cx - e.x, cy - e.y)]);
  }
  return { ...distancesFrom(g, seeds), used: seeds.length };
}

// Whether the straight line between two cells' centres stays on floor.
function inSight(g, a, b) {
  const [ax, ay] = centreOf(g, a), [bx, by] = centreOf(g, b);
  const steps = Math.ceil((Math.hypot(bx - ax, by - ay) / g.cell) * 3);
  for (let s = 1; s < steps; s++) {
    const t = s / steps, c = Math.floor((ax + (bx - ax) * t - g.x0) / g.cell), r = Math.floor((ay + (by - ay) * t - g.y0) / g.cell);
    if (c < 0 || r < 0 || c >= g.w || r >= g.h || !g.free[r * g.w + c]) return false;
  }
  return true;
}

// Which way the arrow on cell i points: [dx, dy] of length 1, or null.
function wayOut(g, field, i) {
  const look = Math.ceil(LOOK_M / g.cell) + 1;
  let best = -1;
  for (let j = field.from[i], n = 0; j >= 0 && n < look; j = field.from[j], n++) {
    if (!inSight(g, i, j)) break;
    best = j;
  }
  if (best < 0) return null;
  const [ax, ay] = centreOf(g, i), [bx, by] = centreOf(g, best), l = Math.hypot(bx - ax, by - ay);
  return l > 1e-6 ? [(bx - ax) / l, (by - ay) / l] : null;
}

// The arrows: a Float32Array of [x, y, dx, dy] for each, in the map's frame.
export function arrows(g, field, spacing = SPACING_M) {
  const clear = clearance(g), cand = [];
  const step = Math.max(1, Math.round(spacing / g.cell)), lattice = step * g.cell;
  for (let i = 0; i < g.free.length; i++) {
    if (!g.free[i] || !Number.isFinite(field.dist[i]) || field.dist[i] < NEAR_EXIT_M || field.from[i] < 0) continue;
    const cl = Math.min(CLEAR_CELLS, Math.floor(clear[i] + 1e-6));
    if (cl < 1) continue;
    // How far the cell is from the lattice's nearest point: the lattice goes through cell centres, so large rooms
    // get a regular pattern and a corridor's middle line gets one every `spacing`.
    const c = i % g.w, r = (i - c) / g.w, dc = Math.abs(c - Math.round(c / step) * step), dr = Math.abs(r - Math.round(r / step) * step);
    cand.push({ i, key: -cl * 1e4 + dc * dc + dr * dr, cl });
  }
  cand.sort((a, b) => a.key - b.key);
  // Greedy: the best cell first, then any cell no other arrow is near. A spatial hash of buckets a lattice step wide.
  const bw = Math.ceil(g.w / step) + 1, buckets = new Map(), out = [];
  const near = (x, y, m) => {
    const bc = Math.floor((x - g.x0) / lattice), br = Math.floor((y - g.y0) / lattice), reach = Math.ceil(m / lattice);
    for (let r = br - reach; r <= br + reach; r++) {
      for (let c = bc - reach; c <= bc + reach; c++) {
        for (const [px, py] of buckets.get(r * bw + c) || []) if (Math.hypot(px - x, py - y) < m) return true;
      }
    }
    return false;
  };
  for (const { i, cl } of cand) {
    const [x, y] = centreOf(g, i);
    if (near(x, y, cl >= CLEAR_MIN_CELLS ? spacing * 0.9 : spacing * 1.4)) continue;
    const dir = wayOut(g, field, i);
    if (!dir) continue;
    const key = Math.floor((y - g.y0) / lattice) * bw + Math.floor((x - g.x0) / lattice);
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push([x, y]);
    out.push(x, y, dir[0], dir[1]);
  }
  return new Float32Array(out);
}
