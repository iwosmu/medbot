import assert from "node:assert/strict";
import { test } from "node:test";
import { openCameraReceiver } from "../src/medbot/static/camera-receiver.js";
import { mountFleetCamera } from "../src/medbot/static/fleet-camera.js";

const next = () => new Promise((resolve) => setImmediate(resolve));

class Connection extends EventTarget {
  iceGatheringState = "complete";
  addTransceiver(kind, options) {
    assert.equal(kind, "video");
    assert.equal(options.direction, "recvonly");
  }
  async createOffer() { return { type: "offer", sdp: "offer" }; }
  async setLocalDescription(description) { this.localDescription = description; }
  async setRemoteDescription(description) { this.remoteDescription = description; }
  close() { this.closed = true; }
}

test("closing during WHEP negotiation releases a late server session", async (t) => {
  t.mock.method(globalThis, "fetch", async (path, options) => {
    calls.push([path, options.method]);
    if (options.method === "POST") return new Promise((done) => { answer = done; });
    return new Response(null, { status: 204 });
  });
  const previous = globalThis.RTCPeerConnection;
  globalThis.RTCPeerConnection = Connection;
  t.after(() => { globalThis.RTCPeerConnection = previous; });
  const calls = [];
  let answer;
  const view = openCameraReceiver({ onTrack: assert.fail, onLost: assert.fail });
  await next();
  assert.deepEqual(calls, [["/whep", "POST"]]);
  view.close();
  answer(new Response("answer", {status: 201, headers: {Location: "/whep/a123"}}));
  await next();
  assert.deepEqual(calls, [["/whep", "POST"], ["/whep/a123", "DELETE"]]);
  assert.equal(view.connection.remoteDescription, undefined);
  view.close();
  assert.equal(calls.length, 2);
});

class Element extends EventTarget {
  hidden = false;
  value = "";
  checked = false;
  children = [];
  append(node) { this.children.push(node); }
  removeAttribute(name) { delete this[name]; }
  remove() { this.removed = true; }
  load() {}
  pause() {}
}

test("local recordings preview without a network request and selected frames clear when robot access ends", async (t) => {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  const previous = {window: globalThis.window, document: globalThis.document};
  let video;
  const frameBlob = new Blob(["jpeg fixture"], {type: "image/jpeg"});
  globalThis.window = new EventTarget();
  globalThis.document = {
    getElementById: node,
    createElement(tag) {
      if (tag === "video") return video = Object.assign(new Element(), {
        readyState: 2, videoWidth: 800, videoHeight: 600, currentTime: 18,
      });
      assert.equal(tag, "canvas");
      return {getContext: () => ({drawImage() {}}), toBlob: (done) => done(frameBlob)};
    },
  };
  t.after(() => Object.assign(globalThis, previous));
  t.mock.method(globalThis, "fetch", assert.fail);
  const camera = mountFleetCamera();
  camera.setSite({robot_id: "cerber", simulated: true});
  assert.equal(node("camera-open").hidden, true);
  node("camera-recording").files = [new Blob(["local recording"], {type: "video/mp4"})];
  node("camera-recording").onchange();
  assert.match(video.src, /^blob:/);
  video.dispatchEvent(new Event("loadeddata"));
  assert.equal(node("capture-frame").hidden, false);
  await node("capture-frame").onclick();
  assert.equal(camera.selectedFrame().blob, frameBlob);
  assert.equal(node("frame-origin").textContent, "Local recording at 18.0 s");
  assert.equal(node("brief-consent").checked, false);
  node("brief-consent").checked = true;
  camera.setSite(null);
  assert.equal(camera.selectedFrame(), null);
  assert.equal(node("brief-consent").checked, false);
  assert.equal(node("frame-selection").hidden, true);
  assert.equal(node("camera-dock").hidden, true);
  assert.equal(video.removed, true);
});
