// A made-up building as a point cloud, in the contract's format
// (docs/panel/CONTRACTS.md §2), with the map that belongs to it. For
// scene/perf.html and for looking at the scene before a real scan is here.
// Nothing in the panel itself imports this file.
//
// The building is 24 x 18 m: a corridor through the middle, four rooms to
// the north of it and three to the south, a door to each, some furniture.
// The points lie on its surfaces about as far apart as a scan thinned to
// one point for each voxel, and they are ordered as the contract says:
// one for each 0.12 m, then one for each 0.06 m, then the rest under the
// ceiling, then the ceiling.
//
// Plain JavaScript with no DOM: node can run it too and write the files.

const W = 24, D = 18, HEIGHT = 2.6, CEILING_Z = 2.4, WALL = 0.15;
const RES = 0.05, MARGIN = 1.0, RADIUS = 0.4;

// The same numbers for the same seed, so two runs measure the same cloud.
function random(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// Boxes that stand on the floor: [x0, y0, x1, y1, height, [red, green, blue]].
function boxes() {
  const wall = [222, 218, 208], out = [];
  const add = (x0, y0, x1, y1, h = HEIGHT, colour = wall) => out.push([x0, y0, x1, y1, h, colour]);
  // A wall along x at height y, with gaps for the doors (each 1 m wide, at the given x).
  const along = (y, x0, x1, doors) => {
    let from = x0;
    for (const door of doors) { add(from, y - WALL / 2, door - 0.5, y + WALL / 2); from = door + 0.5; }
    add(from, y - WALL / 2, x1, y + WALL / 2);
  };
  add(0, 0, W, WALL); add(0, D - WALL, W, D); add(0, 0, WALL, D); add(W - WALL, 0, W, D);   // the outside
  along(10, 0, W, [3, 9, 15, 21]);                                                          // the corridor's two sides
  along(8, 0, W, [4, 12, 20]);
  for (const x of [6, 12, 18]) add(x - WALL / 2, 10, x + WALL / 2, D);                      // between the rooms
  for (const x of [8, 16]) add(x - WALL / 2, 0, x + WALL / 2, 8);
  // Furniture: tables, cabinets, beds, a few crates in the corridor.
  const wood = [150, 112, 78], steel = [120, 128, 138], cloth = [70, 110, 150], red = [170, 60, 50], green = [84, 130, 90];
  add(1.2, 12.5, 3.0, 13.4, 0.75, wood); add(4.6, 15.5, 5.6, 17.6, 1.9, steel);
  add(7.0, 16.6, 10.5, 17.6, 0.9, steel); add(8.2, 12.2, 10.0, 13.6, 0.75, wood);
  add(13.0, 11.0, 13.9, 13.0, 0.55, cloth); add(15.2, 11.0, 16.1, 13.0, 0.55, cloth); add(13.2, 16.4, 16.6, 17.6, 1.9, steel);
  add(19.4, 13.0, 22.4, 14.6, 0.75, wood); add(22.6, 10.6, 23.6, 12.0, 1.2, green);
  add(1.0, 1.0, 2.0, 5.5, 1.9, steel); add(4.2, 2.6, 6.4, 3.8, 0.75, wood);
  add(9.4, 0.6, 14.6, 1.6, 0.9, steel); add(10.6, 4.0, 13.4, 5.4, 0.75, wood);
  add(17.4, 0.6, 18.6, 3.0, 1.9, steel); add(20.0, 3.4, 22.6, 5.0, 0.75, wood); add(22.4, 6.4, 23.4, 7.4, 0.6, red);
  add(6.2, 8.3, 7.0, 8.9, 0.6, red); add(17.0, 9.1, 18.2, 9.7, 0.6, green);
  return out;
}

// count: how many points. Returns the cloud's facts and bytes as the files have them, and the map.
export function generateCloud(count, seed = 1) {
  const rnd = random(seed), things = boxes();

  // Every surface is a rectangle: a corner, two edges, a colour, and how much the colour wanders.
  const faces = [];
  const face = (o, u, v, colour, grain = 10) => faces.push({ o, u, v, colour, grain, area: Math.hypot(...u) * Math.hypot(...v) });
  face([0, 0, 0], [W, 0, 0], [0, D, 0], [128, 104, 84], 22);                 // the floor
  face([0, 0, HEIGHT], [W, 0, 0], [0, D, 0], [236, 236, 232], 6);            // the ceiling
  for (const [x0, y0, x1, y1, h, colour] of things) {
    face([x0, y0, 0], [x1 - x0, 0, 0], [0, 0, h], colour);
    face([x0, y1, 0], [x1 - x0, 0, 0], [0, 0, h], colour);
    face([x0, y0, 0], [0, y1 - y0, 0], [0, 0, h], colour);
    face([x1, y0, 0], [0, y1 - y0, 0], [0, 0, h], colour);
    if (h < HEIGHT) face([x0, y0, h], [x1 - x0, 0, 0], [0, y1 - y0, 0], colour.map((c) => Math.min(255, c + 18)));
  }

  // How far apart the points must be to give a few more than `count`; the few too many are then left out evenly.
  const area = faces.reduce((sum, f) => sum + f.area, 0);
  let apart = Math.sqrt(area / count), total = 0;
  const grid = (f) => [Math.max(1, Math.ceil(Math.hypot(...f.u) / apart)), Math.max(1, Math.ceil(Math.hypot(...f.v) / apart))];
  for (;;) {
    total = faces.reduce((sum, f) => sum + grid(f)[0] * grid(f)[1], 0);
    if (total >= count) break;
    apart *= 0.998;
  }

  const xyz = new Float32Array(count * 3), rgb = new Uint8Array(count * 3);
  let made = 0, n = 0;
  const noise = 0.008; // a scan is not flat to the millimetre
  for (const f of faces) {
    const [nu, nv] = grid(f);
    for (let i = 0; i < nu; i++) for (let j = 0; j < nv; j++) {
      const keep = Math.floor(((made + 1) * count) / total) > Math.floor((made * count) / total);
      made++;
      if (!keep) continue;
      const a = (i + rnd()) / nu, b = (j + rnd()) / nv;
      for (let k = 0; k < 3; k++) xyz[3 * n + k] = f.o[k] + a * f.u[k] + b * f.v[k] + (rnd() - 0.5) * 2 * noise;
      // Boards on the floor, a little shade on everything: something for the eye to hold on to.
      const shade = (rnd() - 0.5) * f.grain + (f.grain > 20 ? (Math.floor(xyz[3 * n + 1] / 0.18) % 2 ? 9 : -9) : 0) - 14 * (1 - xyz[3 * n + 2] / HEIGHT);
      for (let k = 0; k < 3; k++) rgb[3 * n + k] = Math.max(0, Math.min(255, f.colour[k] + shade));
      n++;
    }
  }

  // The contract's order. A point is in the first part when it is the first one in its 0.12 m voxel, and so on.
  const part = new Uint8Array(count), first12 = new Set(), first6 = new Set();
  const key = (i, size) => Math.floor((xyz[3 * i] + 2) / size) + 4096 * (Math.floor((xyz[3 * i + 1] + 2) / size) + 4096 * Math.floor((xyz[3 * i + 2] + 2) / size));
  for (let i = 0; i < count; i++) {
    if (xyz[3 * i + 2] >= CEILING_Z) { part[i] = 3; continue; }
    const k12 = key(i, 0.12), k6 = key(i, 0.06);
    if (!first12.has(k12)) { first12.add(k12); first6.add(k6); part[i] = 0; }
    else if (!first6.has(k6)) { first6.add(k6); part[i] = 1; }
    else part[i] = 2;
  }
  const sizes = [0, 0, 0, 0];
  for (let i = 0; i < count; i++) sizes[part[i]]++;
  const starts = [0, sizes[0], sizes[0] + sizes[1], sizes[0] + sizes[1] + sizes[2]], next = starts.slice();

  const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < count; i++) for (let k = 0; k < 3; k++) {
    const v = xyz[3 * i + k];
    if (v < min[k]) min[k] = v;
    if (v > max[k]) max[k] = v;
  }
  // The file: count x 3 uint16 (x, y, z), then count x 3 uint8 (red, green, blue), little-endian.
  const points = new Uint8Array(count * 9), view = new DataView(points.buffer);
  for (let i = 0; i < count; i++) {
    const at = next[part[i]]++;
    for (let k = 0; k < 3; k++) {
      view.setUint16(6 * at + 2 * k, Math.round(((xyz[3 * i + k] - min[k]) / (max[k] - min[k])) * 65535), true);
      points[6 * count + 3 * at + k] = rgb[3 * i + k];
    }
  }
  const facts = {
    schema: "medbot.cloud/1", points: "generated.points.bin", count,
    min: min.map((v) => +v.toFixed(4)), max: max.map((v) => +v.toFixed(4)), voxel: +apart.toFixed(4), ceiling_z: CEILING_Z,
    ranges: { coarse: starts[1], medium: starts[2], below_ceiling: starts[3] }, source: "scene/gen.js, seed " + seed,
  };

  // The map: 0 not seen (outside), 1 floor, 2 in the way (a wall, a piece of furniture). The top row first.
  const width = Math.round((W + 2 * MARGIN) / RES), height = Math.round((D + 2 * MARGIN) / RES);
  const map = { name: "generated building", width, height, resolution: RES, origin: [-MARGIN, -MARGIN, 0] };
  const cells = new Uint8Array(width * height);
  const column = (x) => Math.floor((x + MARGIN) / RES), row = (y) => height - 1 - Math.floor((y + MARGIN) / RES);
  const fill = (x0, y0, x1, y1, kind) => {
    for (let r = row(y1 - 1e-6); r <= row(y0); r++) for (let c = column(x0); c <= column(x1 - 1e-6); c++) cells[r * width + c] = kind;
  };
  fill(0, 0, W, D, 1);
  for (const [x0, y0, x1, y1] of things) fill(x0, y0, x1, y1, 2);

  // The walkable mask, roughly as the twin makes it: floor with only floor within the robot's radius is
  // allowed (1), and what can be reached from the start, in the corridor, is the robot's area (2).
  const reach = Math.ceil(RADIUS / RES), walkable = new Uint8Array(width * height);
  const near = [];
  for (let dr = -reach; dr <= reach; dr++) for (let dc = -reach; dc <= reach; dc++) if (Math.hypot(dr, dc) * RES < RADIUS) near.push(dr * width + dc);
  for (let r = reach; r < height - reach; r++) for (let c = reach; c < width - reach; c++) {
    const i = r * width + c;
    if (cells[i] !== 1) continue;
    let free = true;
    for (let k = 0; k < near.length; k++) if (cells[i + near[k]] !== 1) { free = false; break; }
    if (free) walkable[i] = 1;
  }
  const start = { x: 1.5, y: 9 };
  const todo = [row(start.y) * width + column(start.x)];
  walkable[todo[0]] = 2;
  while (todo.length) {
    const i = todo.pop();
    for (const step of [-1, 1, -width, width]) if (walkable[i + step] === 1) { walkable[i + step] = 2; todo.push(i + step); }
  }

  return { facts, points, map, cells, walkable, start };
}
