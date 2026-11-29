import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { connectSiteWalk } from "../src/medbot/static/panel/site-walk.js";

test("the medic workspace exposes four matching tool tabs and panels", () => {
  const html = readFileSync(new URL("../src/medbot/static/fleet.html", import.meta.url), "utf8");
  const tabs = [...html.matchAll(/<button\b[^>]*\brole="tab"[^>]*>/g)]
    .map(([tag]) => tag.match(/aria-controls="([^"]+)"/)[1]);
  const panels = [...html.matchAll(/<section\b[^>]*\brole="tabpanel"[^>]*>/g)]
    .map(([tag]) => tag.match(/id="([^"]+)"/)[1]);
  assert.deepEqual(tabs, ["control", "venue", "brief", "events"]);
  assert.deepEqual(panels, tabs);
  assert.doesNotMatch(html, /id="(?:quick-voice|capture|readback|preview-intent|apply-intent)"/);
});

test("the planning panel sends map commands only to the selected twin", (t) => {
  const sent = [];
  const originalSocket = globalThis.WebSocket;
  const originalLocation = globalThis.location;
  let ws;
  globalThis.WebSocket = class {
    static OPEN = 1;
    readyState = 1;
    constructor(address) { ws = this; this.address = address; }
    send(raw) { sent.push(JSON.parse(raw)); }
    close() { this.readyState = 3; }
  };
  globalThis.location = { href: "http://127.0.0.1:8000/" };
  t.after(() => {
    globalThis.WebSocket = originalSocket;
    globalThis.location = originalLocation;
  });

  const walk = connectSiteWalk("cerber-02", () => {});
  assert.equal(ws.address.pathname, "/ws/fleet/cerber-02/twin");
  assert.equal(walk.connection, null);
  assert.equal(walk.goto(10, 5.45), false);
  ws.onmessage({ data: JSON.stringify({ t: "state", pose: { x: 10, y: 5.2, yaw: Math.PI / 2 } }) });
  assert.deepEqual(sent, []);
  assert.equal(walk.goto(10, 5.45), true);
  assert.equal(sent.length, 1);
  assert.ok(Number.isInteger(sent[0].id));
  assert.deepEqual(sent[0], { t: "goto", x: 10, y: 5.45, id: sent[0].id });
  assert.equal(walk.stop(), true);
  assert.deepEqual(sent.at(-1), { t: "stop" });
  walk.close();
  assert.equal(walk.goto(10, 5.45), false);
});
