// The menu's help lines are read at a glance (fix/panel-menu-polish): short, and they keep their meaning.
// static/panel/menu/words.js; tests/test_panel_words.py holds the words of each step.
import { test } from "node:test";
import assert from "node:assert/strict";
import { searchWords, leadWords } from "../src/medbot/static/panel/menu/words.js";

test("the search card's ready line is short and still says what each start does", () => {
  const w = searchWords(null);
  assert.equal(w.title, "Ready");
  assert.ok(w.line.length <= 160, w.line.length + " characters: " + w.line);
  for (const word of ["room", "viewpoints", "passages", "camera", "signal"]) assert.match(w.line, new RegExp(word));
  assert.equal(w.start, true);
});

test("the lead card's ready line is one short sentence", () => {
  const w = leadWords({ state: "idle", exits: 2 }, false);
  assert.equal(w.title, "Ready");
  assert.ok(w.line.length <= 90, w.line);
  assert.match(w.line, /nearest exit/);
  assert.match(w.line, /follow/);
});
