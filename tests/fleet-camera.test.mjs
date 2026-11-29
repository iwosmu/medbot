import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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

test("simulators offer photo upload and verified station video can supply a handoff frame", async (t) => {
  const html = readFileSync(new URL("../src/medbot/static/fleet.html", import.meta.url), "utf8");
  assert.doesNotMatch(html, /accept="video\/\*"|Open local video/);
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  const previous = {window: globalThis.window, document: globalThis.document, RTCPeerConnection: globalThis.RTCPeerConnection};
  let video, peer;
  const frameBlob = new Blob(["jpeg fixture"], {type: "image/jpeg"});
  globalThis.RTCPeerConnection = class extends Connection {
    constructor() { super(); peer = this; }
  };
  globalThis.window = new EventTarget();
  globalThis.document = {
    getElementById: node,
    createElement(tag) {
      if (tag === "video") return video = Object.assign(new Element(), {
        readyState: 2, videoWidth: 800, videoHeight: 600, play: async () => {},
      });
      assert.equal(tag, "canvas");
      return {getContext: () => ({drawImage() {}}), toBlob: (done) => done(frameBlob)};
    },
  };
  t.after(() => Object.assign(globalThis, previous));
  const calls = [];
  t.mock.method(globalThis, "fetch", async (path, {method}) => {
    calls.push([path, method]);
    if (method === "POST") return new Response("answer", {status: 201, headers: {Location: "/whep/test"}});
    return new Response(null, {status: 204});
  });
  const camera = mountFleetCamera();
  camera.setSite({robot_id: "cerber", simulated: true});
  assert.equal(node("camera-dock").hidden, true);
  assert.equal(node("camera-open").hidden, true);
  assert.equal(node("frame").disabled, false);
  node("camera-open").onclick();
  assert.equal(video, undefined);
  assert.deepEqual(calls, []);
  camera.setSite({robot_id: "cerber", simulated: false});
  assert.equal(node("camera-open").hidden, false);
  node("camera-open").onclick();
  await next();
  assert.deepEqual(calls, [["/whep", "POST"]]);
  const stream = {};
  peer.dispatchEvent(Object.assign(new Event("track"), {streams: [stream], track: {kind: "video"}}));
  assert.equal(video.srcObject, stream);
  video.dispatchEvent(new Event("loadeddata"));
  assert.equal(node("capture-frame").hidden, false);
  await node("capture-frame").onclick();
  assert.equal(camera.selectedFrame().blob, frameBlob);
  assert.equal(camera.selectedFrame().source, "station_camera");
  assert.match(node("frame-origin").textContent, /^Station camera \d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC$/);
  assert.equal(node("brief-consent").checked, false);
  node("brief-consent").checked = true;
  camera.setSite(null);
  assert.equal(camera.selectedFrame(), null);
  assert.equal(node("brief-consent").checked, false);
  assert.equal(node("frame-selection").hidden, true);
  assert.equal(node("camera-dock").hidden, true);
  assert.equal(node("frame").disabled, true);
  assert.equal(video.removed, true);
  assert.deepEqual(calls, [["/whep", "POST"], ["/whep/test", "DELETE"]]);
});
