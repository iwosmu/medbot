import assert from "node:assert/strict";
import { test } from "node:test";
import { displaySiteScan } from "../src/medbot/static/panel/site-scan.js";
import { state, on } from "../src/medbot/static/panel/state.js";
import { clearStationLayers, displayStationMap, refreshStationAnnotations } from "../src/medbot/static/fleet-planning-map.js";

test("site changes select distinct views of the release and clear the previous capture", () => {
  const release = {
    reference: true,
    map: { cells: "/api/fleet/cerber/scan/cells" },
    cloud: { source: "Untitled_Scan_13_19_42.ply" },
  };
  const positions = [];
  for (const scene of ["overview", "east-corridor", "south-corridor"]) {
    displaySiteScan(scene, release);
    positions.push(state.map.startView);
  }
  assert.equal(positions[0], undefined); // use the renderer's fit to the whole building
  assert.notDeepEqual(positions[1], positions[2]);

  const scan = { ...release, reference: false, cloud: { source: "another-building.ply" } };
  assert.equal(displaySiteScan("east-corridor", scan).caption, "Site-specific map");
  assert.equal(state.map.startView, undefined);
  assert.equal(state.cloud, null); // the fleet viewer never downloads the points payload
  displaySiteScan("east-corridor", { map: null, cloud: null });
  assert.equal(state.map, null);
  assert.equal(state.cloud, null);
});

test("the hub applies station map layers, drops stale results and clears station overlays on site change", async (t) => {
  const replies = {
    "/api/map/cloud": { cloud: { points: "/api/map/points" } },
    "/api/map/plan-floor": { plan_floor: { cells: "/api/map/plan-floor/cells" } },
    "/api/areas": { areas: [{ id: "room-1" }] },
    "/api/places": { kinds: [{ kind: "exit" }], places: [{ id: "centre-exit" }] },
  };
  const requests = [];
  t.mock.method(globalThis, "fetch", async (path, options) => {
    requests.push(path);
    assert.equal(options.method ?? "GET", "GET");
    return Response.json(replies[path]);
  });
  const current = new AbortController();
  const map = { name: "Station test floor", version: 3, cells: "/api/map/cells" };
  const copy = await displayStationMap(map, current.signal);
  assert.match(copy.caption, /Station test floor/);
  assert.deepEqual(requests.sort(), Object.keys(replies).sort());
  assert.equal(state.map.cells, "/api/map/cells");
  assert.equal(state.map.walkable, "/api/twin/walkable");
  assert.equal(state.planFloor.cells, "/api/map/plan-floor/cells");
  assert.equal(state.areas[0].id, "room-1");
  assert.equal(state.places[0].id, "centre-exit");

  const geometryEvents = [];
  const unsubscribe = ["map", "cloud", "planFloor"].map((key) => on(key, () => geometryEvents.push(key)));
  requests.length = 0;
  replies["/api/places"].places = [{ id: "new-exit" }];
  await refreshStationAnnotations(state.map, current.signal);
  unsubscribe.forEach((off) => off());
  assert.equal(state.places[0].id, "new-exit");
  assert.deepEqual(requests.sort(), ["/api/areas", "/api/places"]);
  assert.deepEqual(geometryEvents, []);

  const stale = displayStationMap({ name: "Old station" }, current.signal);
  current.abort();
  clearStationLayers();
  displaySiteScan("east-corridor", { map: { cells: "/api/fleet/cerber-02/scan/cells" } });
  await stale;
  assert.equal(state.map.cells, "/api/fleet/cerber-02/scan/cells");
  assert.equal(state.planFloor, null);
  assert.deepEqual(state.areas, []);
  assert.deepEqual(state.places, []);
});
