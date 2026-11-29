import assert from "node:assert/strict";
import { setImmediate as next } from "node:timers/promises";
import { test } from "node:test";
import { mountSteering } from "../src/medbot/static/panel/steering.js";
import { state } from "../src/medbot/static/panel/state.js";

test("planner voice proposals require consent, the same robot grant and a separate confirmation", async (t) => {
  const nodes = [];
  t.mock.method(globalThis, "setInterval", () => 1);
  const previous = { document: globalThis.document, window: globalThis.window };
  globalThis.window = new EventTarget();
  globalThis.document = {
    createElement(tag) {
      const el = { tag, value: "", append() {}, setAttribute(k, v) { this[k] = v; } };
      nodes.push(el);
      return el;
    },
  };
  t.after(() => {
    globalThis.window.dispatchEvent(new Event("pagehide"));
    Object.assign(globalThis, previous);
    state.twin = null; state.online = false;
  });
  let context = "first";
  const sent = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    assert.equal(url, "/api/fleet/cerber-02/voice/access");
    return Response.json({ context });
  });
  state.online = true;
  state.twin = { pose: { x: 3, y: 2, yaw: 0 } };
  mountSteering({ append() {} }, "cerber-02", {
    goto(x, y) { sent.push([x, y]); return true; },
    stop() { sent.push("stop"); return true; },
  });
  await next();
  const agree = nodes.find((n) => n.type === "checkbox");
  const input = nodes.find((n) => n.type === "text");
  const preview = nodes.find((n) => n.textContent === "Preview command");
  const confirm = nodes.find((n) => n.className === "button button--go");
  assert.equal(input.disabled, true);
  agree.checked = true; agree.onchange();
  input.value = "move the robot to the right"; input.oninput();
  preview.onclick(); await next();
  assert.equal(confirm.textContent, "Confirm 25 cm right");
  assert.deepEqual(sent, []);
  context = "renewed";
  await confirm.onclick();
  assert.deepEqual(sent, []);
  assert.equal(confirm.hidden, true);
  agree.checked = true; agree.onchange();
  input.value = "right"; input.oninput(); preview.onclick(); await next();
  await confirm.onclick();
  assert.deepEqual(sent, ["stop", [3, 1.75]]);
  await confirm.onclick(); // the same proposal cannot command a second step
  assert.deepEqual(sent, ["stop", [3, 1.75]]);
});
