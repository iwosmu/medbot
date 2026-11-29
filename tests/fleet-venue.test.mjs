import {test} from "node:test";
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";
import {describeLocation, describeMatch, mountVenueLocation} from "../src/medbot/static/fleet-venue.js";

function form(t, search, showResults) {
  const previous = globalThis.document, nodes = new Map();
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, {value:"", checked:false});
    return nodes.get(id);
  }
  globalThis.document = {getElementById:node};
  t.after(() => { globalThis.document = previous; });
  const venue = mountVenueLocation(search, showResults);
  const campus = {robot_id:"cerber", latitude:52.541, longitude:13.213};
  const park = {robot_id:"cerber-02", latitude:52.5, longitude:13.4};
  venue.setSite(campus);
  venue.setVisible(true);
  function edit(id, value) {
    const field = node(id);
    field.value = value;
    (field.oninput || field.onchange)();
  }
  function consent() {
    node("venue-consent").checked = true;
    node("venue-consent").onchange();
  }
  return {node, venue, edit, consent, campus, park};
}

test("public venue lookup bounds entered decimal coordinates, requires permission for each search and scopes drafts by robot", async (t) => {
  const calls = [], f = form(t, async data => calls.push(data));
  assert.match(f.node("venue-location").textContent, /Assigned venue pin/);
  await f.node("lookup").onclick();
  assert.deepEqual(calls, []);
  f.edit("venue-mode","manual_pin");
  for (const [lat, lon] of [["","13"],["90.1","0"],["0","181"],["1e1","3"],["52abc","13"]]) {
    f.edit("venue-lat",lat); f.edit("venue-lon",lon);
    assert.equal(f.node("venue-consent").disabled,true);
    assert.equal(f.venue.lookupCoordinates(), null);
    f.consent();
    await f.node("lookup").onclick();
  }
  assert.deepEqual(calls, []);
  f.edit("venue-lat","-52.25"); f.edit("venue-lon","13.75");
  f.consent();
  await f.node("lookup").onclick();
  assert.deepEqual(calls, [{latitude:-52.25, longitude:13.75}]);
  assert.deepEqual(f.venue.lookupCoordinates(), calls[0]);
  assert.equal(f.node("venue-consent").checked, false);
  f.venue.setSite(f.park);
  assert.equal(f.node("venue-lat").value,"");
  assert.deepEqual(f.venue.lookupCoordinates(), {});
  assert.match(f.node("venue-location").textContent,/52.50000/);
  f.venue.setSite(f.campus);
  assert.equal(f.node("venue-lat").value,"-52.25");
  assert.equal(f.node("lookup").disabled,true);
  f.node("venue-reset").onclick();
  f.consent();
  await f.node("lookup").onclick();
  assert.deepEqual(calls.at(-1), {});
});

test("fresh station fixes reset permission when the chosen pin changes, including fallback to a stale fix's assigned venue", () => {
  const context = {origin:"station_gps",latitude:52.5,longitude:13.4,observed_at:"2026-11-28T10:00:00Z",age_s:8,accuracy_m:12};
  assert.match(describeLocation(context), /Station GPS fix.*measured.*8 s old.*accuracy 12 m/);
  assert.match(describeLocation({origin:"assigned_pin", latitude:52,longitude:13,fix_stale:true}), /last station fix expired/);
  assert.match(describeMatch({method:"nearby_landmark", venue:"A monument",distance_m:70}), /Nearby landmark.*70 m.*unconfirmed/);
  assert.match(describeMatch({method:"ambiguous"}), /Several places/);
  assert.match(describeMatch({method:"unresolved"}), /could not identify/);
});

test("an old lookup cannot unlock an active lookup after cycling between robots", async (t) => {
  const jobs = [];
  const f = form(t, () => new Promise(done => jobs.push(done)));
  f.consent();
  const first = f.node("lookup").onclick();
  f.venue.setSite(f.park); f.venue.setSite(f.campus);
  f.consent();
  f.venue.setContext({origin:"station_gps",latitude:52.543,longitude:13.215});
  assert.equal(f.node("venue-consent").checked,false);
  f.consent();
  const second = f.node("lookup").onclick();
  jobs[0](); await first;
  assert.equal(f.venue.busy,true);
  jobs[1](); await second;
  assert.equal(f.venue.busy,false);
});

test("an unlocated planning map needs public coordinates or a current station fix", async t => {
  const calls = [], f = form(t, async payload => calls.push(payload));
  f.venue.setSite({robot_id:"cerber", planning_map_name:"demo-floor", latitude:null, longitude:null});
  assert.match(f.node("venue-location").textContent, /GPS is unavailable/);
  assert.equal(f.node("venue-consent").disabled, true);
  f.consent();
  await f.node("lookup").onclick();
  assert.deepEqual(calls, []);
  f.venue.setContext({origin:"station_gps", latitude:52.55, longitude:13.6});
  assert.equal(f.node("venue-consent").disabled, false);
  f.consent();
  assert.equal(f.node("lookup").disabled, false);
  f.venue.setContext({origin:"unknown"});
  assert.equal(f.node("lookup").disabled, true);
  assert.equal(f.node("venue-consent").checked, false);
  f.edit("venue-mode","manual_pin");
  f.edit("venue-lat","52.5");
  f.edit("venue-lon","13.45");
  f.consent();
  await f.node("lookup").onclick();
  assert.deepEqual(calls, [{latitude:52.5, longitude:13.45}]);
});

test("the venue selector offers station location and entered public coordinates", () => {
  const html = readFileSync(new URL("../src/medbot/static/fleet.html", import.meta.url), "utf8");
  const selector = html.match(/<select id="venue-mode">([\s\S]*?)<\/select>/)[1];
  assert.deepEqual([...selector.matchAll(/<option value="([^"]+)"/g)].map(m => m[1]), ["default", "manual_pin"]);
  assert.match(describeLocation({origin:"simulation_pin", latitude:52.48, longitude:13.439}), /Simulated deployment pin.*rehearsal/);
});

test("only this tab visit and selected fix may display a completed live lookup", async t => {
  const jobs = [], painted = [];
  const f = form(t, (pin, signal, robot) => new Promise((resolve, reject) => {
    jobs.push({pin, robot, signal, resolve, reject});
  }), (data, message, error) => painted.push({data, message, error}));
  const search = () => { f.consent(); return f.node("lookup").onclick(); };
  const last = () => painted.at(-1);
  const result = name => ({sources: [{title: name}], summary: {text: name}, schedule: {scope: name}});

  const first = search();
  jobs[0].resolve(result("first")); await first;
  assert.deepEqual(last().data, result("first"));
  const delayed = search();
  assert.equal(last().data, null);
  assert.match(last().message, /Searching Tavily/);
  f.venue.setVisible(false);
  assert.equal(jobs[1].signal.aborted, true);
  assert.equal(last().message, "");
  f.consent();
  await f.node("lookup").onclick();
  assert.equal(jobs.length, 2);
  f.venue.setVisible(true);
  assert.equal(f.node("venue-consent").checked, false);
  const current = search();
  jobs[2].resolve(result("current")); await current;
  jobs[1].resolve(result("delayed")); await delayed;
  assert.deepEqual(last().data, result("current"));

  f.edit("venue-mode","manual_pin");
  assert.equal(last().data, null);
  f.edit("venue-lat","52.6"); f.edit("venue-lon","13.5");
  const manual = search();
  f.edit("venue-lon","13.4");
  assert.equal(jobs[3].signal.aborted,true);
  assert.equal(f.node("venue-consent").checked, false);
  const failed = search();
  jobs[3].reject(new Error("old request failed")); await manual;
  assert.match(last().message, /Searching Tavily/);
  jobs[4].reject(new Error("Tavily unavailable")); await failed;
  assert.deepEqual(last(), {data:null, message:"Tavily unavailable", error:true});
  assert.equal(f.node("lookup").disabled, true);

  const robot = search();
  f.venue.setSite(f.park);
  jobs[5].resolve(result("previous robot")); await robot;
  assert.equal(last().data, null);
  assert.equal(last().message, "");
});

test("station GPS updates retain searches for the same usable public pin", async t => {
  let shown, resolve, signal;
  const f = form(t, (_, active) => {
    signal = active;
    return new Promise(done => { resolve = done; });
  }, data => { shown = data; });
  const fix = {origin:"station_gps", latitude:52.51007, longitude:13.45009,
    observed_at:"2026-11-29T10:00:00Z", age_s:3, accuracy_m:5};
  const newer = {...fix, observed_at:"2026-11-29T10:00:05Z", latitude:52.51011, accuracy_m:12};
  f.venue.setContext(fix);
  f.consent();
  f.venue.setContext(newer);
  assert.equal(f.node("venue-consent").checked, true);
  const pending = f.node("lookup").onclick();
  f.venue.setContext({...newer, observed_at:"2026-11-29T10:00:08Z", accuracy_m:250});
  assert.equal(signal.aborted, false);
  resolve({sources:[]}); await pending;
  f.venue.setContext({...newer, observed_at:"2026-11-29T10:00:15Z", age_s:2, accuracy_m:8});
  assert.deepEqual(shown, {sources:[]});
  assert.equal(f.node("venue-consent").checked, false);
  f.venue.setContext({...fix, latitude:52.511});
  assert.equal(shown, null);
  f.venue.setContext(fix);
  f.consent();
  const lowAccuracy = f.node("lookup").onclick();
  f.venue.setContext({...fix, accuracy_m:251});
  assert.equal(signal.aborted, true);
  assert.equal(f.venue.lookupCoordinates(), null);
  assert.equal(f.node("venue-consent").disabled, true);
  resolve({sources:[{title:"out of date"}]}); await lowAccuracy;
  assert.equal(shown, null);
  f.venue.setContext(fix); f.consent();
  const fresh = f.node("lookup").onclick();
  resolve({sources:[]}); await fresh;
  f.venue.setContext({...fix, origin:"assigned_pin", fix_stale:true});
  assert.equal(shown, null);
  assert.deepEqual(f.venue.lookupCoordinates(), {});
  f.venue.setContext({...fix, fix_stale:true});
  assert.equal(f.venue.lookupCoordinates(), null);
  assert.equal(f.node("lookup").disabled, true);
});

test("a handoff keeps the selected public pin across tabs and uses the station after reset", async t => {
  const f = form(t, () => assert.fail("Changing selection cannot start research"));
  f.venue.setContext({origin:"station_gps", latitude:52.48, longitude:13.44});
  f.edit("venue-mode", "manual_pin");
  f.edit("venue-lat", "52.51"); f.edit("venue-lon", "13.39");
  f.venue.setVisible(false);
  assert.deepEqual(f.venue.lookupCoordinates(), {latitude:52.51, longitude:13.39});
  f.venue.setVisible(true);
  f.node("venue-reset").onclick();
  f.venue.setVisible(false);
  assert.deepEqual(f.venue.lookupCoordinates(), {});
  f.venue.setContext({origin:"unknown"});
  assert.equal(f.venue.lookupCoordinates(), null);
});
