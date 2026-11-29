// node --test tests/declutter.test.mjs
// Which label gives way when two meet (src/medbot/static/panel/scene/declutter.js).

import test from "node:test";
import assert from "node:assert/strict";
import { giveWay } from "../src/medbot/static/panel/scene/declutter.js";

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

test("a fixed thing never gives way, and a name may lie over a sign", () => {
  const items = [
    { box: box(0, 0, 22, 22), rank: 3, fixed: true },  // a sign
    { box: box(10, 0), rank: 2 },                       // a pin's name over it: stays, the sign is under it in rank
    { box: box(5, 5), rank: 5 },                        // a room's name on both: gives way
    { box: box(0, 30, 22, 22), rank: 0, fixed: true },  // an incident's disc on the room's name: fixed, stays
  ];
  assert.deepEqual([...giveWay(items)], [2]);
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
