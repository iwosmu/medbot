// The animated paths' pure helpers (src/medbot/static/panel/scene/fx/geom.js): node --test tests/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { WALK_MPS, between, busyFrom, cerberBusy, leadLine, lengthOf, pathWords, personWords, pointAt, project, resample, routeMode, simplify, walkWords } from "../src/medbot/static/panel/scene/fx/geom.js";

const L = [[0, 0], [10, 0], [10, 5]];

test("length and the point half way along", () => {
  assert.equal(lengthOf(L), 15);
  assert.deepEqual(pointAt(L, 0.5), [7.5, 0]);
  assert.deepEqual(pointAt(L, 1), [10, 5]);
  assert.deepEqual(pointAt(L, 0), [0, 0]);
});

test("resample keeps both ends and spaces the points evenly", () => {
  const r = resample(L, 16);
  assert.equal(r.length, 16);
  assert.deepEqual(r[0], [0, 0]);
  assert.deepEqual(r[15], [10, 5]);
  for (let i = 1; i < r.length; i++) assert.ok(Math.abs(Math.hypot(r[i][0] - r[i - 1][0], r[i][1] - r[i - 1][1]) - 1) < 1e-9);
});

test("a morph goes from the old shape to the new one, through shapes between", () => {
  const a = [[0, 0], [0, 10]], b = [[2, 0], [2, 10]];
  const n = 11;
  assert.deepEqual(between(a, b, 0, n), resample(a, n));
  assert.deepEqual(between(a, b, 1, n), resample(b, n));
  const mid = between(a, b, 0.5, n);
  assert.ok(mid.every((p) => Math.abs(p[0] - 1) < 1e-9));
});

test("simplify drops the points on a straight line, keeps the corner", () => {
  const dense = [];
  for (let i = 0; i <= 100; i++) dense.push([i / 10, 0]);
  for (let i = 1; i <= 50; i++) dense.push([10, i / 10]);
  const s = simplify(dense);
  assert.deepEqual(s, [[0, 0], [10, 0], [10, 5]]);
});

test("the walk time is rounded and says it is a guess", () => {
  assert.equal(WALK_MPS, 1.2);
  assert.equal(walkWords(23), "about 20 s");
  assert.equal(walkWords(2), "about 5 s");
  assert.equal(walkWords(108), "about 1 min 30 s");
  assert.equal(walkWords(600), "about 8 min");
});

test("the label: kind, metres, time, and what is not to be trusted", () => {
  assert.equal(pathWords("AED", 23.4), "AED · 23 m · about 20 s");
  assert.equal(pathWords("Exit", 40, { guessed: true }), "Exit · 40 m · about 35 s · not scanned");
  assert.equal(pathWords("Exit", 40, { smoky: true }), "Exit · 40 m · about 35 s · the usual way is in smoke");
  assert.equal(pathWords("Exit", 0, { closed: true }), "Exit · no clear way");
});

// --- one route on the map --------------------------------------------------------------------------------

test("a point projects onto the path: metres along it and how far off", () => {
  assert.deepEqual(project(L, [5, 1]), { along: 5, off: 1 });
  const p = project(L, [11, 3]);
  assert.equal(p.along, 13);
  assert.equal(p.off, 1);
  assert.equal(project(L, [-2, 0]).along, 0);
  assert.equal(project([], [1, 1]).off, Infinity);
});

test("the lead's line goes on to the exit itself, and not twice to the same point", () => {
  assert.deepEqual(leadLine([[0, 0], [10, 0]], { x: 11.5, y: 0 }), [[0, 0], [10, 0], [11.5, 0]]);
  assert.deepEqual(leadLine([[0, 0], [10, 0]], { x: 10, y: 0.01 }), [[0, 0], [10, 0]]);
  assert.deepEqual(leadLine([[0, 0], [10, 0]], null), [[0, 0], [10, 0]]);
  assert.equal(leadLine([[0, 0]], { x: 1, y: 1 }), null);
});

test("the led person's label says how far behind Cerber they are along the path", () => {
  const line = [[0, 0], [10, 0], [10, 10]];
  assert.equal(personWords(line, [10, 2], [8.5, 0]), "Person · 3.5 m behind");
  assert.equal(personWords(line, [4, 0], [6, 0.2]), "Person · 2.0 m ahead");
  assert.equal(personWords(line, [4, 0], [4, 5]), "Person · 5.0 m away"); // off the path: the straight distance
  assert.equal(personWords(line, [4, 0], [4.1, 0]), "Person");             // beside Cerber: no number
  assert.equal(personWords(line, null, [4, 0]), "Person");
  assert.equal(personWords(line, [4, 0], null), "");
});

test("Cerber is busy while it leads, searches or walks a plan; a lead that is idle is not", () => {
  assert.equal(cerberBusy({}), false);
  assert.equal(cerberBusy({ lead: "idle" }), false);
  for (const s of ["planned", "walking", "looking", "at_exit", "ended"]) assert.equal(cerberBusy({ lead: s }), true, s);
  assert.equal(cerberBusy({ search: "walking" }), true);
  assert.equal(cerberBusy({ search: "done" }), false);
  assert.equal(cerberBusy({ search: "stopped" }), false);
  assert.equal(cerberBusy({ walking: true }), true);
});

test("busy from the panel's state: the twin's lead, search and goal, or the real robot's walk", () => {
  assert.equal(busyFrom({ twin: { goal: null, lead: { state: "idle" }, search: null } }, false), false);
  assert.equal(busyFrom({ twin: { goal: { x: 1, y: 2 } } }, false), true);
  assert.equal(busyFrom({ twin: { goal: null, lead: { state: "walking" } } }, false), true);
  assert.equal(busyFrom({ twin: { goal: null, search: { phase: "looking" } } }, false), true);
  assert.equal(busyFrom({ twin: { goal: { x: 1, y: 2 } }, walk: { state: "idle" } }, true), false); // the twin's walk is not the real robot's
  assert.equal(busyFrom({ walk: { state: "walking" } }, true), true);
  assert.equal(busyFrom({ walk: { state: "idle", lead: { state: "turning" } } }, true), true);
  assert.equal(busyFrom({}, false), false);
});

test("the nearest routes: none while busy, the picked one when idle, all three from a person tag", () => {
  assert.equal(routeMode({ busy: true, fromPerson: true }), "none");
  assert.equal(routeMode({ busy: false }), "picked");
  assert.equal(routeMode({ busy: false, fromPerson: true }), "all");
});
