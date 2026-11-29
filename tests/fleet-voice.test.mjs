import assert from "node:assert/strict";
import { test } from "node:test";
import { proposeVoiceAction, confirmVoiceAction } from "../src/medbot/static/fleet-voice.js";
import { connectSiteWalk } from "../src/medbot/static/panel/site-walk.js";

const workspace = {
  id: "cerber-02",
  epoch: 3,
  role: "Medic",
  consented: true,
  words: "Open the planning panel.",
};

test("voice navigation stays bound to the current robot, session, transcript and consent", () => {
  const proposal = proposeVoiceAction(workspace);
  assert.equal(confirmVoiceAction(proposal, workspace).type, "planning");
  for (const change of [
    { consented: false }, { id: "cerber-03" }, { role: "Volunteer" },
    { epoch: 4 }, { words: "show the mission review" },
  ]) {
    assert.equal(confirmVoiceAction(proposal, { ...workspace, ...change }), null);
  }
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

test("the medic hub accepts spoken navigation and rejects local and model-proposed movement", () => {
  const sites = [
    { robot_id: "cerber", name: "Cerber 01", location: null, planning_map_name: "demo-floor" },
    { robot_id: "cerber-02", name: "Cerber 02", location: "Lustgarten" },
  ];
  const context = { ...workspace, sites };
  for (const [words, type] of [
    ["Please open the planning panel", "planning"], ["open robot controls", "planning"],
    ["show mission activity", "tab"], ["show the mission review", "review"],
    ["switch to Cerber two", "site"], ["select Demo floor", "site"],
  ]) {
    const proposed = proposeVoiceAction({ ...context, words });
    assert.equal(proposed?.type, type, words);
  }
  assert.equal(proposeVoiceAction({ ...context, words: "open robot access" }).tab, "control");
  assert.equal(proposeVoiceAction({ ...context, words: "Show today's debrief" }, "review").type, "review");
  for (const granted of [false, true]) {
    for (const words of ["forward", "move the robot to the right", "stop", "right then left", "do not move right"]) {
      const atHub = { ...context, granted, simulated: true, driveReady: true, words };
      assert.equal(proposeVoiceAction(atHub), null);
      assert.equal(proposeVoiceAction(atHub, "motion:right"), null);
    }
  }
});
