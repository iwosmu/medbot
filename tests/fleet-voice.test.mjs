import assert from "node:assert/strict";
import { test } from "node:test";
import { proposeVoiceAction, confirmVoiceAction } from "../src/medbot/static/fleet-voice.js";
import { connectSiteWalk } from "../src/medbot/static/panel/site-walk.js";

const rehearsal = {
  id: "cerber-02",
  epoch: 3,
  role: "Volunteer",
  words: "Forward.",
  granted: true,
  consented: true,
  simulated: true,
  driveReady: true,
};

test("movement confirmation expires across site, session, socket, transcript or consent changes", () => {
  const proposal = proposeVoiceAction(rehearsal);
  assert.deepEqual(confirmVoiceAction(proposal, rehearsal).vector, [0.25, 0]);
  for (const change of [
    { simulated: false },
    { granted: false },
    { consented: false },
    { driveReady: false },
    { mapControl: true },
    { connection: {} },
    { id: "cerber-03" },
    { role: "Medic" },
    { epoch: 4 },
    { words: "back" },
  ]) {
    assert.equal(
      confirmVoiceAction(proposal, { ...rehearsal, ...change }),
      null,
      JSON.stringify(change),
    );
  }
});

test("a confirmed map step and stop use the selected twin and its current heading", (t) => {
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
  assert.equal(walk.step(0.25, 0), false);
  ws.onmessage({ data: JSON.stringify({ t: "state", pose: { x: 10, y: 5.2, yaw: Math.PI / 2 } }) });
  const context = { ...rehearsal, mapControl: true, connection: walk.connection };
  const proposed = proposeVoiceAction(context);
  assert.match(proposed.label, /25 cm/);
  assert.deepEqual(sent, []);
  assert.equal(confirmVoiceAction(proposed, { ...context, connection: {} }), null);
  const action = confirmVoiceAction(proposed, context);
  assert.equal(walk.step(...action.vector), true);
  assert.deepEqual(sent, [{ t: "stop" }, { t: "goto", x: 10, y: 5.45, id: 1 }]);
  const left = { ...context, words: "left" };
  assert.equal(walk.step(...confirmVoiceAction(proposeVoiceAction(left), left).vector), true);
  assert.deepEqual(sent.at(-1), { t: "goto", x: 9.75, y: 5.2, id: 2 });
  const stop = { ...context, words: "stop" };
  assert.deepEqual(confirmVoiceAction(proposeVoiceAction(stop), stop).vector, [0, 0]);
  assert.equal(walk.stop(), true);
  assert.deepEqual(sent.at(-1), { t: "stop" });
  walk.close();
  assert.equal(walk.step(0.25, 0), false);
});

test("only complete allowlisted volunteer turns propose simulated motion", () => {
  assert.equal(proposeVoiceAction({ ...rehearsal, id: "cerber", simulated: false }), null);
  for (const words of ["do not go forward", "back then forward", "", "Open venue research"])
    assert.equal(proposeVoiceAction({ ...rehearsal, words }), null);
  const medic = { ...rehearsal, role: "Medic", words: "Show activity" };
  assert.equal(confirmVoiceAction(proposeVoiceAction(medic), medic).tab, "events");
  const actor = { ...rehearsal, role: "Patient actor", words: "forward" };
  assert.equal(confirmVoiceAction(proposeVoiceAction(actor), actor).type, "reply");
  assert.equal(proposeVoiceAction({ ...actor, consented: false }), null);
});
