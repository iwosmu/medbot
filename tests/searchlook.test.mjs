// node --test tests/searchlook.test.mjs
// The simulated search's visual rules (src/medbot/static/panel/scene/searchlook.js).

import test from "node:test";
import assert from "node:assert/strict";
import { cellTone, findRadius, isLooking, isRunning, rayLength, showsReport, viewpointMarks } from "../src/medbot/static/panel/scene/searchlook.js";

test("a frontier is drawn only while the search runs, then as seen floor", () => {
  assert.equal(cellTone(4, true), 4);
  assert.equal(cellTone(4, false), 1);
  for (const v of [0, 1, 2, 3]) assert.equal(cellTone(v, false), v);
  assert.equal(cellTone(9, true), 0); // an unknown value is drawn as not seen: nothing
});

test("running and looking phases", () => {
  assert.equal(isRunning({ phase: "paused" }), true);
  assert.equal(isLooking({ phase: "paused" }), false);
  for (const phase of ["returning", "done", "stopped"]) assert.equal(isRunning({ phase }), false);
  assert.equal(isRunning(null), false);
});

test("viewpoints: looked-from dots, rings still to visit, the next left out while walking", () => {
  const points = [[0, 0], [1, 0], [2, 0], [3, 0]];
  assert.deepEqual(viewpointMarks({ phase: "walking", points, next: 1 }), ["done", null, "later", "later"]);
  assert.deepEqual(viewpointMarks({ phase: "looking", points, next: 1 }), ["done", "later", "later", "later"]);
});

test("nothing of the viewpoints stays after the run", () => {
  const points = [[0, 0], [1, 0]];
  for (const phase of ["returning", "done", "stopped"]) assert.deepEqual(viewpointMarks({ phase, points, next: 2 }), []);
  assert.deepEqual(viewpointMarks(null), []);
});

test("the report point shows only while Cerber walks back to it", () => {
  const report_to = { x: 1, y: 2 };
  assert.equal(showsReport({ phase: "returning", report_to }), true);
  assert.equal(showsReport({ phase: "done", report_to }), false);
  assert.equal(showsReport({ phase: "returning", report_to: null }), false);
});

test("a ray ends near the wall, not a half step past it", () => {
  const wall = 1.37, step = 0.025;
  const d = rayLength((t) => t >= wall, 4, step);
  assert.ok(d < wall && wall - d < step / 8, `${d} should be just short of ${wall}`);
  assert.equal(rayLength(() => false, 4, step), 4);
});

test("a find's ring is never smaller than a person seen from above", () => {
  assert.equal(findRadius(0.2), 0.6);
  assert.equal(findRadius(1.4), 1.4);
  assert.equal(findRadius(undefined), 0.6);
});
