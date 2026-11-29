// The floors' geometry (src/medbot/static/panel/floors.js): where a floor's plate lies in the frame the scene is drawn in.
// node --test tests/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { frameOf, intoFrame, placeIn, between, gapFor, mapBox, boxIn, topDown } from "../src/medbot/static/panel/floors.js";

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, a + " is not " + b);
const ground = { id: "g", level: 0, offset: { x: 0, y: 0, yaw_deg: 0 }, map: { origin: [0, 0, 0], width: 100, height: 50, resolution: 0.1 } };
const upper = { id: "u", level: 1, offset: { x: 50, y: 0, yaw_deg: 90 }, map: { origin: [-35, 3, 0], width: 1480, height: 720, resolution: 0.05 } };

test("a floor's frame is its offset, the turn in radians", () => {
  const f = frameOf(upper);
  near(f.x, 50); near(f.y, 0); near(f.yaw, Math.PI / 2);
  assert.deepEqual(frameOf({ level: 2 }), { x: 0, y: 0, yaw: 0 });
});

test("a floor drawn in its own frame lies at the origin, unturned", () => {
  const p = placeIn(frameOf(upper), upper);
  near(p.x, 0); near(p.y, 0); near(p.yaw, 0);
});

test("the upper floor in the ground floor's frame, and the other way round", () => {
  const up = placeIn(frameOf(ground), upper);
  near(up.x, 50); near(up.y, 0); near(up.yaw, Math.PI / 2);
  const down = placeIn(frameOf(upper), ground); // the building's origin, seen from the upper floor: (0, 50), turned back
  near(down.x, 0); near(down.y, 50); near(down.yaw, -Math.PI / 2);
  // A point of the building at (38.5, 33.4) is the upper floor's (33.4, 11.5): the made-up building's north elevators.
  const e = intoFrame(frameOf(upper), 38.5, 33.4);
  near(e.x, 33.4, 1e-9); near(e.y, 11.5, 1e-9);
});

test("between two frames the turn goes the short way", () => {
  const m = between({ x: 0, y: 0, yaw: 0.1 }, { x: 2, y: 4, yaw: 2 * Math.PI - 0.1 }, 0.5);
  near(m.x, 1); near(m.y, 2); near(m.yaw, 0);
});

test("the gap is a third of the building, within 5 and 24 m", () => {
  near(gapFor(10), 5); near(gapFor(40), 12.8); near(gapFor(200), 24);
});

test("a map's box, and the box of a turned floor", () => {
  assert.deepEqual(mapBox(ground), [0, 0, 10, 5]);
  const b = boxIn(frameOf(ground), upper, [0, 0, 10, 2]); // turned a quarter: x of the floor is y of the building
  near(b[0], 48); near(b[1], 0); near(b[2], 50); near(b[3], 10);
});

test("the switch lists the top level first", () => {
  assert.deepEqual(topDown([ground, upper, { id: "b", level: -1 }]).map((f) => f.id), ["u", "g", "b"]);
});
