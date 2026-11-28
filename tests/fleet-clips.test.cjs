// Exercise component lifetime, consent, and track selection without a browser, camera, or network.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const vm = require("node:vm");

function fixture() {
  const track = {kind: "video", readyState: "live", enabled: true, muted: false};
  const preview = {readyState: 4, videoWidth: 640, videoHeight: 360,
    srcObject: {getVideoTracks: () => [track], getTracks: () => [track, {kind:"audio"}]}};
  const document = Object.assign(new EventTarget(), {hidden: false, querySelector: () => preview,
    createElement: () => Object.assign(new EventTarget(), {append(){}})});
  const controls = new Map();
  class Element {
    constructor() {this.isConnected = true;}
    getAttribute() {return "cerber";}
    attachShadow() {
      this.shadowRoot = {querySelector: key => {
        if (!controls.has(key)) controls.set(key, Object.assign(new EventTarget(), {
          pause(){}, load(){}, removeAttribute(){}, replaceChildren(){}}));
        return controls.get(key);
      }};
      return this.shadowRoot;
    }
  }
  const recordings = [], uploads = [];
  class Recorder {
    static isTypeSupported(type) {return type.startsWith("video/webm");}
    constructor(stream) {this.state = "inactive"; recordings.push(stream);}
    start() {this.state = "recording";}
    stop() {
      this.state = "inactive";
      queueMicrotask(() => {
        this.ondataavailable({data:new Blob(["video fixture"])});
        this.onstop();
      });
    }
  }
  let Component, permit = "grant1";
  const MediaStream = class {constructor(tracks){this.tracks=tracks;}};
  const window = Object.assign(new EventTarget(), {MediaStream, MediaRecorder: Recorder});
  const customElements = {get(){}, define(name, cls){Component=cls;}};
  async function fetch(url, init) {
    assert.match(url, /^\/api\/fleet\/cerber\/clips/);
    if (init.method === "POST") {
      uploads.push({url, init});
      return new Response("{}", {status:201});
    }
    return permit ? new Response('{"clips":[]}', {headers:{"X-MedBot-Clip-Grant":permit}}) : new Response(null,{status:403});
  }
  const context = {window, document, customElements, HTMLElement: Element, MediaStream,
    MediaRecorder: Recorder, AbortController, AbortSignal, Blob, URLSearchParams, performance,
    setInterval, clearInterval, setTimeout, clearTimeout, fetch};
  vm.runInNewContext(readFileSync(join(__dirname,"../src/medbot/static/fleet-clips.js"),"utf8"),context);
  const component = new Component();
  component.connectedCallback();
  return {component, document, controls, track, uploads, recordings, changeGrant(value){permit=value;}};
}

const tick = () => new Promise(resolve => setImmediate(resolve));

test("records video only after consent, posts the grant observed at start, clears consent", async () => {
  const {component, controls, track, recordings, uploads} = fixture();
  try {
    await tick();
    await component.begin();
    assert.equal(recordings.length,0);
    controls.get("input").checked=true;
    await component.begin();
    assert.equal(recordings.length,1);
    assert.equal(recordings[0].tracks.length,1);
    assert.equal(recordings[0].tracks[0],track);
    component.finish();
    await tick();
    assert.equal(uploads.length,1);
    assert.match(uploads[0].url,/consent=true/);
    assert.equal(uploads[0].init.headers["X-MedBot-Clip-Grant"],"grant1");
    assert.equal(controls.get("input").checked,false);
  } finally {component.disconnectedCallback();}
});

test("revocation or hidden console discards buffered media without upload", async () => {
  for (const scenario of ["changed grant","page hidden"]) {
    const {component, controls, document, changeGrant, uploads} = fixture();
    try {
      await tick();
      controls.get("input").checked=true;
      await component.begin();
      if (scenario === "changed grant") {changeGrant("different"); await component.refresh(false);}
      else {document.hidden=true; document.dispatchEvent(new Event("visibilitychange"));}
      await tick();
      assert.equal(component.active,null);
      assert.equal(uploads.length,0);
      assert.equal(controls.get("input").checked,false);
      assert.equal(component.permit,null);
    } finally {component.disconnectedCallback();}
  }
});
