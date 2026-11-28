import assert from "node:assert/strict";
import { test } from "node:test";
import { proposeVoiceAction, confirmVoiceAction } from "../src/medbot/static/fleet-voice.js";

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
