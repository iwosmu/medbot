import { test } from "node:test";
import assert from "node:assert/strict";
import { mountMissionNotebook } from "../src/medbot/static/fleet-notebook.js";

class Element {
  value = ""; checked = false;
  children = [];
  append(...nodes) { this.children.push(...nodes); }
  focus() {}
  replaceChildren() { this.children = []; }
  querySelectorAll() { return []; }
}
const next = () => new Promise((resolve) => setImmediate(resolve));

function fixture(t, {encode, send, transcript} = {}) {
  const before = {window: globalThis.window, document: globalThis.document};
  const nodes = new Map(), pending = new Map(), posted = [], fetched = [];
  let index = 0, saved = [], image;
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  globalThis.window = new EventTarget();
  globalThis.document = Object.assign(new EventTarget(), { hidden: false, getElementById: node, createElement: () => new Element() });
  t.after(() => Object.assign(globalThis, before));
  t.mock.method(globalThis, "setTimeout", (run, ms) => { const id = ++index; pending.set(id, {ms,run}); return id; });
  t.mock.method(globalThis, "clearTimeout", (id) => pending.delete(id));
  const notebook = mountMissionNotebook({
    selectedImage: () => image,
    encode: encode || (async () => "selected-jpeg"),
    read: async (path, options) => {
      fetched.push(path);
      if (path === "/voice/operator/transcript") return transcript(options);
      return {mission_id:"m1", notes:saved, total:saved.length, period_seconds:60};
    },
    post: async (path, body, signal) => {
      posted.push({path, body, signal});
      if (send) return await send();
      saved.push({id:saved.length + 1, created_at:"2026-11-28T20:00:00Z", status:"ready", summary:"Evidence noted.", evidence:{T1:"Mission events"}, source_ids:["T1"]});
      return {status:"saved", note:saved.at(-1), mission_id:"m1"};
    },
  });
  function check(id, enabled) {
    const input = node(id); input.checked = enabled; input.onchange();
  }
  function tick() {
    assert.equal(pending.size, 1);
    const [id, task] = [...pending.entries()][0];
    assert.equal(task.ms, 120000);
    pending.delete(id);
    task.run();
  }
  function select() {
    image = {source:"local_recording", label:"Local recording at 18.0 s", blob:new Blob(["jpeg"], {type:"image/jpeg"})};
    notebook.selectionChanged();
    return image;
  }
  return {node, posted, fetched, pending, notebook, check, tick, select};
}

test("periodic notes require opt-in, exclude unsaved conversation drafts, send a selected frame once and stop when hidden", async (t) => {
  const f = fixture(t);
  f.notebook.setSite("cerber");
  await next();
  assert.equal(f.node("note-periodic").disabled, true);
  assert.equal(f.pending.size, 0);
  f.node("note-conversation").value = "Draft, still being typed";
  f.node("note-objective").value = "Objective being edited";
  f.check("note-consent", true);
  f.check("note-periodic", true);
  f.select();
  f.tick();
  await next();
  assert.deepEqual(f.posted[0].body, {consent:true,periodic:true});
  f.check("note-frame", true);
  f.tick();
  await next();
  assert.deepEqual(f.posted[1].body, {consent:true,periodic:true,image_base64:"selected-jpeg",source:"local_recording"});
  assert.equal(f.node("note-frame").checked, false);
  f.tick();
  await next();
  assert.deepEqual(f.posted[2].body, {consent:true,periodic:true});
  globalThis.document.hidden = true;
  document.dispatchEvent(new Event("visibilitychange"));
  assert.equal(f.pending.size, 0);
  assert.equal(f.node("note-periodic").checked, false);
  globalThis.document.hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  await next();
  assert.equal(f.pending.size, 0);
});

test("a manual note saves the human conversation under that robot and never starts periodic notes", async (t) => {
  const f = fixture(t);
  f.notebook.setSite("cerber-02");
  await next();
  f.check("note-consent", true);
  f.node("note-objective").value = "Confirm rendezvous";
  f.node("note-conversation").value = "Medic confirmed the public meeting point.";
  f.node("note-save").onclick();
  f.node("note-save").onclick();
  await next();
  assert.equal(f.posted.length, 1);
  assert.equal(f.posted[0].path, "/api/fleet/cerber-02/notes");
  assert.deepEqual(f.posted[0].body, {consent:true, periodic:false, objective:"Confirm rendezvous",conversation_outcome:"Medic confirmed the public meeting point."});
  assert.equal(f.node("note-conversation").value, "");
  assert.equal(f.pending.size, 0);
});

test("changing a selected frame during encoding prevents submission, and changing robots cancels pending updates", async (t) => {
  let done;
  const f = fixture(t, {encode: () => new Promise((resolve) => done = resolve)});
  f.notebook.setSite("cerber");
  await next();
  f.check("note-consent", true);
  f.select();
  f.check("note-frame", true);
  f.node("note-save").onclick();
  f.select();
  done("old-frame");
  await next();
  assert.deepEqual(f.posted, []);
  f.check("note-periodic", true);
  f.check("note-frame", true);
  f.tick();
  f.notebook.setSite("cerber-02");
  done("wrong-scope");
  await next();
  assert.deepEqual(f.posted, []);
  assert.equal(f.node("note-consent").checked, false);
  assert.equal(f.pending.size, 0);
});

test("mission finish cancels the pending periodic request and suppresses stale completion", async (t) => {
  let done;
  const f = fixture(t, {send: () => new Promise((resolve) => done = resolve)});
  f.notebook.setSite("cerber");
  await next();
  f.check("note-consent", true); f.check("note-periodic", true); f.tick();
  assert.equal(f.pending.size, 0);
  f.notebook.pauseForReview();
  assert.equal(f.posted[0].signal.aborted, true);
  f.notebook.finished();
  done({status:"saved"});
  await next();
  assert.equal(f.pending.size, 0);
  assert.equal(f.node("notebook-inputs").disabled, true);
  assert.match(f.node("note-status").textContent, /finished/);
});

test("one selected finalized station turn stays a local draft until reviewed and explicitly shared", async (t) => {
  const f = fixture(t, {transcript: async () => ({turns:[
    {channel:"scene",text:"Still speaking",final:false},
    {channel:"scene",text:"I can hear the operator.",final:true},
    {channel:"medic",text:"Private follow-up.",final:true},
  ]})});
  f.notebook.setSite("cerber", true);
  await next();
  assert.ok(!f.fetched.includes("/voice/operator/transcript"));
  f.check("note-consent", true);
  f.check("note-periodic", true);
  await f.node("note-load-turns").onclick();
  const select = f.node("note-turn");
  assert.equal(select.children.length, 3);
  assert.ok(select.children.every(item => !item.textContent.includes("Still speaking")));
  select.value = "0"; select.onchange();
  f.node("note-use-turn").onclick();
  assert.equal(f.node("note-conversation").value, "Person: I can hear the operator.");
  assert.equal(f.node("note-consent").checked, false);
  assert.equal(f.pending.size, 0);
  assert.equal(f.node("note-turn").children.length, 0);
  f.node("note-save").onclick();
  assert.deepEqual(f.posted, []);
  f.node("note-conversation").value = "Person confirmed the audio link works.";
  f.check("note-consent", true);
  f.node("note-save").onclick();
  await next();
  assert.deepEqual(f.posted[0].body, {consent:true,periodic:false,conversation_outcome:"Person confirmed the audio link works."});
});

test("a late transcript never appears after leaving the native station and simulated sites never request it", async (t) => {
  let done;
  const f = fixture(t, {transcript: () => new Promise((resolve) => done = resolve)});
  f.notebook.setSite("cerber", true);
  await next();
  const request = f.node("note-load-turns").onclick();
  f.notebook.setSite("cerber-02", false);
  await next();
  done({turns:[{channel:"scene",text:"Previous person", final:true}]});
  await request;
  assert.equal(f.node("note-call").hidden,true);
  assert.equal(f.node("note-turn").children.length,0);
  await f.node("note-load-turns").onclick();
  assert.equal(f.fetched.filter(path => path === "/voice/operator/transcript").length,1);
});
