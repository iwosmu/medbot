// The fire drill's model and planner (src/medbot/static/panel/drill/): node --test tests/*.test.mjs
// Made-up floors only, drawn as text: "#" a wall, "." floor. The first row is the top; cells of 0.4 m.
import test from "node:test";
import assert from "node:assert/strict";
import {
  ALARM_DELAY_S, ALPHA_KW_S2, CLOSED_OD, HEAD_SPACING_M, SPRAY_R_M, createDrill, gridFromMap, gridFromRows, runDrill, tickWords,
} from "../src/medbot/static/panel/drill/model.js";
import { drillRoute, planWay } from "../src/medbot/static/panel/drill/plan.js";
import { pathWords } from "../src/medbot/static/panel/scene/fx/geom.js";

const CELL = 0.4;
// A floor of w x h cells, all wall, and a function to cut floor into it (rows from the bottom, as the grid has them).
function floor(w, h) {
  const rows = Array.from({ length: h }, () => Array(w).fill("#"));
  const cut = (c0, r0, c1, r1) => { for (let r = r0; r < r1; r++) for (let c = c0; c < c1; c++) rows[h - 1 - r][c] = "."; };
  return { cut, grid: () => gridFromRows(rows.map((r) => r.join("")), CELL) };
}
const at = (g, x, y) => Math.floor(y / g.cell) * g.w + Math.floor(x / g.cell);
const mean = (sim, g, c0, r0, c1, r1) => {
  let sum = 0, n = 0;
  for (let r = r0; r < r1; r++) for (let c = c0; c < c1; c++) { sum += sim.smoke[r * g.w + c]; n++; }
  return sum / n;
};

// Two rooms side by side, a solid wall between them; and a room with a door onto a long corridor.
function twoRooms() {
  const f = floor(52, 22);
  f.cut(1, 1, 25, 21);   // room A
  f.cut(27, 1, 51, 21);  // room B, behind a wall of two cells
  return f.grid();
}
function roomAndCorridor() {
  const f = floor(100, 30);
  f.cut(2, 8, 27, 28);   // the room, 10 x 8 m
  f.cut(12, 6, 15, 8);   // its door, 1.2 m
  f.cut(2, 1, 98, 6);    // the corridor, 2 m wide, 38 m long
  return f.grid();
}

test("walls block smoke", () => {
  const g = twoRooms();
  const sim = createDrill({ grid: g, fire: { x: 5, y: 4 } });
  sim.stepTo(240);
  assert.ok(mean(sim, g, 1, 1, 25, 21) > CLOSED_OD, "room A fills");
  assert.equal(mean(sim, g, 27, 1, 51, 21), 0, "room B stays clear: no side to mix across");
});

test("a closed room fills before the corridor", () => {
  const g = roomAndCorridor();
  const sim = createDrill({ grid: g, fire: { x: 5, y: 7 } });
  let t = 0;
  while (mean(sim, g, 2, 8, 27, 28) < CLOSED_OD && t < 600) sim.stepTo((t += 5));
  assert.ok(t < 600, "the room fills within the drill");
  assert.ok(mean(sim, g, 50, 1, 98, 6) < 0.05 * CLOSED_OD, "the far corridor is still nearly clear when the room is full");
  sim.stepTo(600);
  assert.ok(mean(sim, g, 20, 1, 60, 6) > 0.01, "then the smoke leaves the room through its door");
});

test("only heads near the fire open, one by one, in order of distance", () => {
  const f = floor(60, 60);
  f.cut(1, 1, 59, 59); // one large room, 23 x 23 m
  const g = f.grid();
  const fire = { x: 11.9, y: 11.3 };
  const { sim, events } = runDrill({ grid: g, fire, seed: 3 });
  const opened = sim.heads.filter((h) => h.openAt != null).sort((a, b) => a.openAt - b.openAt);
  assert.ok(opened.length >= 1 && opened.length < sim.heads.length / 4, "a few heads open, not all: " + opened.length + " of " + sim.heads.length);
  const far = (h) => Math.hypot(h.x - sim.fire.x, h.y - sim.fire.y);
  for (const h of opened) assert.ok(far(h) <= 2 * HEAD_SPACING_M, "head " + h.n + " is near the fire");
  for (let i = 1; i < opened.length; i++) {
    assert.ok(opened[i].openAt > opened[i - 1].openAt, "one by one, not at once");
    assert.ok(far(opened[i]) >= far(opened[i - 1]) - 0.3, "nearer heads first");
  }
  assert.deepEqual(events.filter((e) => e.kind === "head").map((e) => e.n), opened.map((h) => h.n));
});

test("an open head over the fire ends its growth", () => {
  const f = floor(40, 40);
  f.cut(1, 1, 39, 39);
  const g = f.grid();
  const sim = createDrill({ grid: g, fire: { x: 8, y: 8 } });
  sim.stepTo(600);
  const held = sim.events.find((e) => e.kind === "controlled");
  assert.ok(held, "a head holds the fire");
  const head = sim.heads.find((h) => h.n === held.n);
  assert.ok(Math.hypot(head.x - sim.fire.x, head.y - sim.fire.y) <= SPRAY_R_M);
  assert.ok(sim.q() < ALPHA_KW_S2 * held.t * held.t, "it is smaller now than when the head opened");
  const fresh = createDrill({ grid: g, fire: { x: 8, y: 8 } });
  fresh.stepTo(held.t + 30);
  const a = fresh.q();
  fresh.stepTo(held.t + 60);
  assert.ok(fresh.q() < a, "and it keeps dying down");
});

test("the alarm follows the first detector", () => {
  const { events } = runDrill({ grid: roomAndCorridor(), fire: { x: 5, y: 7 } });
  const first = events.find((e) => e.kind === "detector");
  const alarm = events.find((e) => e.kind === "alarm");
  assert.ok(first && alarm);
  assert.equal(first.n, 1);
  assert.ok(Math.abs(alarm.t - (first.t + ALARM_DELAY_S)) < 1e-9);
  assert.equal(events.filter((e) => e.kind === "alarm").length, 1, "one alarm, however many detectors");
  assert.equal(tickWords(first), "detector 1 · " + Math.floor(first.t / 60) + ":" + String(Math.floor(first.t % 60)).padStart(2, "0"));
});

test("the same seed gives the same run", () => {
  const g = roomAndCorridor();
  const a = runDrill({ grid: g, fire: { x: 5, y: 7 }, seed: 7 });
  const b = runDrill({ grid: g, fire: { x: 5, y: 7 }, seed: 7 });
  assert.deepEqual(a.events, b.events);
  assert.deepEqual(a.keys.at(-1).smoke, b.keys.at(-1).smoke);
  const c = createDrill({ grid: g, fire: { x: 5, y: 7 }, seed: 8 });
  assert.notDeepEqual(c.heads.map((h) => h.bulb), a.sim.heads.map((h) => h.bulb), "another seed: other bulbs");
  // A saved state played on gives the same as the run itself: what the time line's scrub relies on.
  const sim = a.sim;
  sim.load(a.keys[12]);
  sim.stepTo(125);
  const again = createDrill({ grid: g, fire: { x: 5, y: 7 }, seed: 7 });
  again.stepTo(125);
  assert.deepEqual(sim.smoke, again.smoke);
});

test("a fire where there is no floor is refused", () => {
  assert.throws(() => createDrill({ grid: twoRooms(), fire: { x: 10.4, y: 30 } }), /no floor/); // far off the floor
});

// --- the drill's planner ------------------------------------------------------------------------------

// From the left, an exit on the right; a short corridor straight across, and a long one round the top.
function twoWays() {
  const f = floor(40, 24);
  f.cut(1, 1, 4, 23);    // the start's hall
  f.cut(36, 1, 39, 23);  // the exit's hall
  f.cut(4, 2, 36, 5);    // the short corridor
  f.cut(4, 18, 36, 21);  // the long way round
  return f.grid();
}
const exit = { id: "e1", kind: "exit", name: "Exit", x: 15.0, y: 1.4 };

test("the drill's way out leaves a smoky corridor for a longer clear one", () => {
  const g = twoWays();
  const from = { x: 1.0, y: 1.4 };
  const clear = planWay(g, null, from, [exit]);
  assert.ok(clear.usual && clear.clear && !clear.usual.smoky);
  // Smoke in the short corridor.
  const closed = new Uint8Array(g.w * g.h);
  for (let r = 2; r < 5; r++) for (let c = 15; c < 22; c++) closed[r * g.w + c] = 1;
  const p = planWay(g, closed, from, [exit]);
  assert.ok(p.usual.smoky, "the usual way is in smoke");
  assert.ok(p.clear, "a clear way is found");
  assert.ok(p.clear.length_m > p.usual.length_m + 5, "it is longer: round the top");
  assert.ok(p.clear.path.some(([, y]) => y > 7), "it goes through the long corridor");
  const route = drillRoute(p);
  assert.equal(route.smoky, true);
  assert.equal(route.closed, false);
  assert.equal(pathWords("Exit", route.path_m, route), "Exit · " + Math.round(route.path_m) + " m · " + pathWords("", route.path_m).split(" · ").slice(2).join(" · ") + " · the usual way is in smoke");
});

test("the drill's way out says 'no clear way' when there is none", () => {
  const g = twoWays();
  const closed = new Uint8Array(g.w * g.h);
  for (let r = 0; r < g.h; r++) for (let c = 20; c < 22; c++) closed[r * g.w + c] = 1; // both corridors
  const p = planWay(g, closed, { x: 1.0, y: 1.4 }, [exit]);
  assert.equal(p.clear, null);
  assert.deepEqual(p.closedExits, ["e1"], "the exit gets its mark");
  const route = drillRoute(p);
  assert.equal(route.closed, true);
  assert.equal(pathWords("Exit", route.path_m, route), "Exit · no clear way");
});

test("the grid from a map: walls block, a door of 0.9 m passes", () => {
  // 0.05 m cells, 4 m x 2 m: a wall across the middle with a 0.9 m gap.
  const W = 80, H = 40, cells = new Uint8Array(W * H).fill(1);
  for (let r = 0; r < H; r++) for (let c = 39; c < 41; c++) if (r < 10 || r >= 28) cells[r * W + c] = 2;
  const g = gridFromMap({ width: W, height: H, resolution: 0.05, origin: [0, 0, 0] }, cells, null, 0.4);
  assert.equal(g.cell, 0.4);
  const p = planWay(g, null, { x: 0.5, y: 1 }, [{ id: "x", x: 3.5, y: 1 }]);
  assert.ok(p.usual, "the door passes");
  assert.equal(g.free[at(g, 2.0, 0.2)], 0, "the wall blocks");
});
