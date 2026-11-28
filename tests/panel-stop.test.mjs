// The panel's Stop and Space (static/panel/api.js stopAll): the twin's stop, the real walk's, and
// POST /api/walk/stop each time, with no walk known to the page. tests/test_panel_safety.py holds the rest.
import { test } from "node:test";
import assert from "node:assert/strict";

test("stopAll sends POST /api/walk/stop even when the page knows of no real walk", async () => {
  const asked = [];
  globalThis.location = { search: "", protocol: "http:", host: "127.0.0.1:8000" };
  globalThis.WebSocket = class { static OPEN = 1; };
  globalThis.fetch = async (path, init) => {
    asked.push([init.method, path]);
    return { ok: true, status: 200, json: async () => ({ stopped: false }) };
  };
  const api = await import("../src/medbot/static/panel/api.js");
  await api.stopAll(); // the page never started: no twin socket, no walk socket, state.walk empty
  assert.deepEqual(asked, [["POST", "/api/walk/stop"]]);
  await api.stopAll();
  assert.equal(asked.length, 2); // each time
});
