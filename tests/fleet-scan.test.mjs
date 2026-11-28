import assert from "node:assert/strict";
import { test } from "node:test";
import { displaySiteScan } from "../src/medbot/static/panel/site-scan.js";
import { state } from "../src/medbot/static/panel/state.js";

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
