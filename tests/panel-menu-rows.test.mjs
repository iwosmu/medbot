// The menu's rows and its open and close (static/panel/menu/words.js, menu/fold.js): run in node.
import { test } from "node:test";
import assert from "node:assert/strict";

// fold.js keeps the operator's choice in localStorage: a small one for node.
const kept = new Map();
globalThis.localStorage = {
  getItem: (k) => (kept.has(k) ? kept.get(k) : null),
  setItem: (k, v) => kept.set(k, String(v)),
};

const { linksWords, searchRowState, leadRowState, searchWords, leadWords } = await import("../src/medbot/static/panel/menu/words.js");
const { storedOpen } = await import("../src/medbot/static/panel/menu/fold.js");

test("the header's links line counts what is up and what is not set up", () => {
  const links = [{ state: "up" }, { state: "off" }, { state: "off" }, { state: "stale" }];
  assert.equal(linksWords(links), "1 link up, 2 not set up");
  assert.equal(linksWords([{ state: "up" }, { state: "up" }]), "2 links up");
  assert.equal(linksWords([]), "0 links up");
  assert.equal(linksWords(null), "0 links up");
});

test("a search row says Ready unless its own mission runs or ran", () => {
  const ready = searchWords(null);
  assert.equal(searchRowState(ready, null, "room"), "Ready");
  const w = { title: "Exploring", progress: 0.123 };
  assert.equal(searchRowState(w, "building", "building"), "Exploring 12 %");
  assert.equal(searchRowState(w, "building", "room"), "Ready");
  assert.equal(searchRowState({ title: "Searching", progress: null }, "room", "room"), "Searching");
});

test("the lead row's state is short: the plan's exit, or why it is off", () => {
  assert.equal(leadRowState(leadWords({ state: "idle", exits: 2 }, false)), "Ready");
  assert.equal(leadRowState(leadWords({ state: "idle", exits: 0 }, false)), "No exit on the map");
  assert.equal(leadRowState(leadWords(null, true)), "Off");
  const planned = leadWords({ state: "planned", exit: { name: "Main entrance" }, length_m: 22, legs: 3, rules: { leg_m: 3, mps: 0.3, short_m: 1.5 } }, false);
  assert.equal(leadRowState(planned), "Main entrance, 22.0 m");
  // Confirm and Cancel stay as the planned lead's buttons: the menu shows them under the row.
  assert.deepEqual(planned.buttons.map(([what, label]) => [what, label]), [["go", "Confirm"], ["cancel", "Cancel"]]);
});

test("a section's open or closed state is kept per section, and unknown until the operator chooses", () => {
  assert.equal(storedOpen("places"), null);
  localStorage.setItem("medbot.menu.open.places", "1");
  localStorage.setItem("medbot.menu.open.log", "0");
  assert.equal(storedOpen("places"), true);
  assert.equal(storedOpen("log"), false);
});
