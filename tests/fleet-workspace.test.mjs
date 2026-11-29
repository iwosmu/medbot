import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { connectSiteWalk } from "../src/medbot/static/panel/site-walk.js";
import { activityTiming, utcStamp } from "../src/medbot/static/fleet-activity.js";

test("activity shows gateway capture time, mission elapsed time and measured request duration", () => {
  assert.equal(utcStamp("2026-11-29 02:00:00.050"), "2026-11-29T02:00:00.050Z");
  const lookup = {kind: "reference_returned", captured_at: "2026-11-29T02:00:00.050Z",
    duration_ms: 1214.052, correlation_id: "lookup-1"};
  assert.equal(activityTiming(lookup, "2026-11-29 01:58:59.900"),
    "1 min 0.15 s from mission start · Web lookup 1.214 s · Request lookup-1");
  assert.equal(activityTiming({kind: "handoff_ready"}), "");
  assert.equal(activityTiming({kind: "handoff_ready", duration_ms: 500, mission_elapsed_ms: 2200}),
    "2.2 s from mission start · Gemini generation 0.5 s");
  assert.equal(activityTiming({kind: "camera_clip_saved", duration_ms: 8800}), "Clip length 8.8 s");
});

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
