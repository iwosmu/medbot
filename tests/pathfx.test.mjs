// The animated paths' pure helpers (src/medbot/static/panel/scene/fx/geom.js): node --test tests/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { WALK_MPS, between, lengthOf, pathWords, pointAt, resample, simplify, walkWords } from "../src/medbot/static/panel/scene/fx/geom.js";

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
