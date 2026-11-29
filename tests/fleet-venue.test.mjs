import {test} from "node:test";
import assert from "node:assert/strict";
import {describeLocation, describeMatch, mountVenueLocation} from "../src/medbot/static/fleet-venue.js";

function form(t, search) {
  const previous = globalThis.document, nodes = new Map();
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, {value:"", checked:false});
    return nodes.get(id);
  }
  globalThis.document = {getElementById:node};
  t.after(() => { globalThis.document = previous; });
  const venue = mountVenueLocation(search);
  const campus = {robot_id:"cerber", latitude:52.541, longitude:13.213};
  const park = {robot_id:"cerber-02", latitude:52.5, longitude:13.4};
  venue.setSite(campus);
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

test("a device GPS fix is shared only after permission and consent, and a response for another site is discarded", async t => {
  const calls = [], f = form(t, async body => calls.push(body));
  const original = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  let found;
  Object.defineProperty(globalThis, "navigator", {
    configurable:true, value:{geolocation:{getCurrentPosition(success) {found = success;}}},
  });
  t.after(() => original ? Object.defineProperty(globalThis, "navigator", original) : delete globalThis.navigator);
  const position = {coords:{latitude:52.47991, longitude:13.43944, accuracy:8}, timestamp:Date.now()};
  f.edit("venue-mode", "device_gps");
  assert.equal(f.node("lookup").disabled, true);
  f.node("venue-device").onclick();
  found(position);
  assert.match(f.node("venue-location").textContent, /Operator device location/);
  assert.equal(f.node("lookup").disabled, true);
  f.consent();
  await f.node("lookup").onclick();
  assert.deepEqual(calls, [{origin:"device_gps", latitude:52.47991, longitude:13.43944, accuracy_m:8, observed_ms:position.timestamp}]);
  f.node("venue-device").onclick();
  f.venue.setSite(f.park);
  found(position);
  assert.match(f.node("venue-location").textContent, /Assigned venue pin/);
  assert.match(describeLocation({origin:"simulation_pin", latitude:52.48, longitude:13.439}), /Simulated deployment pin.*rehearsal/);
});
