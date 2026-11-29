// The tint's rounded edge (scene/floor.js softMask): a straight side stays where it is, a stair becomes a slope,
// and a strip one cell wide is still shown.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// softMask is pure; floor.js imports three, so take the function's text alone.
const source = readFileSync(new URL("../src/medbot/static/panel/scene/floor.js", import.meta.url), "utf8");
const from = source.indexOf("export function softMask"), to = source.indexOf("\n}\n", from) + 3;
const softAt = Number(/const SOFT_AT = ([0-9.]+)/.exec(source)[1]);
const softMask = new Function("SOFT_AT", source.slice(from, to).replace("export function", "return function"))(softAt);
const EDGE = 128; // the shader draws the edge at half of the alpha

function mask(W, H, on) {
  const m = new Uint8Array(W * H);
  for (let r = 0; r < H; r++) for (let c = 0; c < W; c++) m[r * W + c] = on(c, r) ? 2 : 0;
  return m;
}

test("a straight side stays within a cell of where it was", () => {
  const W = 40, H = 20, out = softMask(mask(W, H, (c) => c < 20), W, H, 2);
  assert.ok(out[10 * W + 18] >= EDGE && out[10 * W + 21] < EDGE);
});

test("a stair becomes a slope: the edge moves a cell or two a row, not four at once", () => {
  const W = 60, H = 60, step = 4;
  const out = softMask(mask(W, H, (c, r) => c < Math.floor(r / step) * step + 10), W, H, 2);
  const edge = (r) => { let c = 0; while (c < W && out[r * W + c] >= EDGE) c++; return c; };
  let most = 0;
  for (let r = 13; r < 40; r++) most = Math.max(most, Math.abs(edge(r) - edge(r - 1)));
  assert.ok(most <= 2, `the largest jump is ${most} cells`);
  assert.ok(Math.abs(edge(22) - (5 * step + 10)) <= 3, "and it stays at the stair");
});

test("a strip one cell wide is kept", () => {
  const W = 30, H = 30, out = softMask(mask(W, H, (c) => c === 15), W, H, 2);
  assert.ok(out[15 * W + 15] >= EDGE && out[15 * W + 18] < EDGE);
});

test("nothing walkable gives nothing", () => {
  assert.equal(softMask(new Uint8Array(100), 10, 10, 2).reduce((a, b) => a + b, 0), 0);
});
