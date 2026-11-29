// node --test tests/declutter.test.mjs
// Which label gives way when two meet (src/medbot/static/panel/scene/declutter.js).

import test from "node:test";
import assert from "node:assert/strict";
import { giveWay, arrange } from "../src/medbot/static/panel/scene/declutter.js";

const box = (x, y, w = 100, h = 20) => [x, y, x + w, y + h];

test("labels apart all stay", () => {
  const gone = giveWay([{ box: box(0, 0), rank: 2 }, { box: box(0, 40), rank: 2 }, { box: box(200, 0), rank: 5 }]);
  assert.equal(gone.size, 0);
});

test("a room's name gives way to a pin's name on it, whatever the order", () => {
  assert.deepEqual([...giveWay([{ box: box(0, 0), rank: 5 }, { box: box(50, 5), rank: 2 }])], [0]);
  assert.deepEqual([...giveWay([{ box: box(50, 5), rank: 2 }, { box: box(0, 0), rank: 5 }])], [1]);
});

test("of two names of the same rank the earlier stays", () => {
  assert.deepEqual([...giveWay([{ box: box(0, 0), rank: 2 }, { box: box(50, 5), rank: 2 }])], [1]);
});

test("a fixed thing never gives way, whatever lies on it", () => {
  const items = [
    { box: box(0, 0, 22, 22), rank: 3, fixed: true },  // fixed, of a low rank
    { box: box(10, 0), rank: 2 },                       // a better thing over it: stays too
    { box: box(5, 5), rank: 5 },                        // a room's name on both: gives way
    { box: box(0, 30, 22, 22), rank: 0, fixed: true },  // an incident's disc on the room's name: fixed, stays
  ];
  assert.deepEqual([...giveWay(items)], [2]);
});

test("of two signs that meet, the one of the better kind stays, whatever the order", () => {
  const aed = { box: box(0, 0, 22, 22), rank: 0.5, sign: true }, lift = { box: box(15, 5, 22, 22), rank: 0.6, sign: true };
  assert.deepEqual([...giveWay([aed, lift])], [1]);
  assert.deepEqual([...giveWay([lift, aed])], [0]);
  // a selected sign is fixed: it stays, and the better kind that meets it gives way
  assert.deepEqual([...giveWay([aed, { ...lift, rank: 0, fixed: true }])], [0]);
});

test("a pin's name whose side is taken by a sign goes to the other side", () => {
  const pin = {};
  const items = [
    { box: box(100, 0, 22, 22), rank: 0, fixed: true, owner: pin },                 // the pin's disc
    { box: box(130, 0, 80, 22), alt: [box(12, 0, 80, 22)], rank: 2.07, owner: pin }, // its name: right, or left
    { box: box(150, 0, 22, 22), rank: 0.5, sign: true },                             // a sign where the name would be
  ];
  const { gone, moved } = arrange(items);
  assert.deepEqual([...gone], []);
  assert.deepEqual([...moved], [[1, 0]]);
});

test("a name gives way when all of its sides are taken, and a moved name holds its new box", () => {
  const a = {}, b = {};
  const items = [
    { box: box(100, 0, 22, 22), rank: 0, fixed: true, owner: a },
    { box: box(130, 0, 80, 22), alt: [box(12, 0, 80, 22)], rank: 2.07, owner: a },
    { box: box(150, 0, 22, 22), rank: 0.5, sign: true },    // on the right box
    { box: box(40, 0, 22, 22), rank: 0.51, sign: true },    // on the left box
  ];
  assert.deepEqual([...arrange(items).gone], [1]);
  // without the left sign a's name moves left; b's name, which lies there, has no free side and gives way
  items[3] = { box: box(20, 4, 60, 18), alt: [box(140, 4, 60, 18)], rank: 2.08, owner: b };
  const { gone, moved } = arrange(items);
  assert.deepEqual([...moved.keys()], [1]);
  assert.deepEqual([...gone], [3]);
  // with a third place to stand, above its dot, b's name takes that one (the second of its other boxes)
  items[3].alt.push(box(20, -40, 60, 18));
  assert.deepEqual([...arrange(items).moved], [[1, 0], [3, 1]]);
});

test("a route's label may lie over a sign, and a sign does not give way to it", () => {
  const items = [
    { box: box(0, 0, 60, 20), rank: 1, over: (k) => !!k.sign },  // the route's label
    { box: box(20, 0, 22, 22), rank: 0.5, sign: true },
  ];
  assert.deepEqual([...giveWay(items)], []);
});

test("a name gives way to another pin's disc, not to its own", () => {
  const a = {}, b = {};
  const items = [
    { box: box(0, 0, 22, 22), rank: 0, fixed: true, owner: a },
    { box: box(18, 0), rank: 2, owner: a },              // touches its own disc: stays
    { box: box(60, 30, 22, 22), rank: 0, fixed: true, owner: b },
    { box: box(90, 10), rank: 2.01, owner: b },          // lies on a's name: gives way
  ];
  assert.deepEqual([...giveWay(items)], [3]);
  // a's name over b's disc: the disc is never covered, so a's name gives way and b's name is free.
  items[2].box = box(60, 0, 22, 22);
  items[3].box = box(90, 0);
  assert.deepEqual([...giveWay(items)], [1]);
});

test("a name that gave way blocks nothing", () => {
  // b gives way to a; c meets only b, so c stays.
  const gone = giveWay([{ box: box(0, 0), rank: 2 }, { box: box(80, 0), rank: 2 }, { box: box(170, 0), rank: 2 }]);
  assert.deepEqual([...gone], [1]);
});
