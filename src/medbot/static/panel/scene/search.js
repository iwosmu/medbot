// The simulated search on the floor (docs/search.md, src/medbot/twin/search.py). The visual language
// is searchlook.js's; in short:
//
//   still to visit      small hollow rings (Search this room). The next one is left out while Cerber
//                       walks to it: the path's goal mark (marks.js) is there, and two rings on one spot read as a double
//   looked from         small faint dots
//   where Cerber looks  a pale fan from the robot with a crisp edge, as wide as the ASSUMED field of view
//                       and as far as the search counts on seeing; cut where the map's cells are in the
//                       way, as the twin's own line of sight is. Only while the search walks and looks.
//   the find            the one loud mark: a filled ring of its error radius (0.6 m at least) and a
//                       thin halo, in the Injured person's colour. Its pin (pins.js) carries the label
//   the error radius    the same mark round each incident that carries one ("radius", metres)
//   the report point    where Cerber goes back to report: a wide ring round the goal mark, only while
//                       it walks back there
//
// After the run nothing of this stays but the find. Explore the building has no viewpoints: its
// growing map and the hidden people are explore.js's layers. These are WebGL meshes; the card's
// simulated camera view (index.js, drawEye) leaves them out, as a camera would.
//
// Flat on the floor, as marks.js draws the path. Nothing here with the real robot.

import { BufferAttribute, BufferGeometry, CircleGeometry, DoubleSide, Group, Line, LineBasicMaterial, Mesh, MeshBasicMaterial, RingGeometry, Vector3 } from "three";
import { colourOf } from "./util.js";
import { findRadius, isLooking, rayLength, showsReport, viewpointMarks } from "./searchlook.js";

const LIFT_M = 0.025;          // over the floor's picture, under the path (util.js LIFT.path is 0.03)
const RAYS = 64;               // the fan's rays: enough for a smooth edge, cheap each frame
const STEP_FACTOR = 0.5;       // a ray steps half a cell at a time, then halves back to the edge (rayLength)

const flat = (geometry) => geometry.rotateX(-Math.PI / 2);
const soft = (name, fallback, opacity) => new MeshBasicMaterial({ color: colourOf(name, fallback), transparent: true, opacity, depthWrite: false, side: DoubleSide });

export function createSearchMarks() {
  const object = new Group();
  const ink = {
    done: soft("--text-3", "#8E8E93", 0.55),
    later: soft("--accent", "#1E9E52", 0.7),
    fan: soft("--accent", "#1E9E52", 0.12),
    find: soft("--casualty", "#E07800", 1),
    findFill: soft("--casualty", "#E07800", 0.2),
    findHalo: soft("--casualty", "#E07800", 0.75),
    report: soft("--access-point", "#0A84FF", 0.9),
  };
  const fanEdgeInk = new LineBasicMaterial({ color: colourOf("--accent", "#1E9E52"), transparent: true, opacity: 0.55, depthWrite: false });
  const ring = flat(new RingGeometry(0.12, 0.16, 40));
  const dot = flat(new CircleGeometry(0.045, 16));
  const reportRing = flat(new RingGeometry(0.28, 0.32, 48));
  const unitDisc = flat(new CircleGeometry(1, 64));

  const points = new Group(), radii = new Group(), report = new Group();
  const fanGeometry = new BufferGeometry();
  fanGeometry.setAttribute("position", new BufferAttribute(new Float32Array(3 * (RAYS + 2)), 3));
  fanGeometry.setIndex([...Array(RAYS)].flatMap((_, i) => [0, i + 1, i + 2]));
  const fan = new Mesh(fanGeometry, ink.fan);
  // The fan's edge: the apex, the arc, back to the apex. Shares the fan's positions.
  const edgeGeometry = new BufferGeometry();
  edgeGeometry.setAttribute("position", fanGeometry.attributes.position);
  edgeGeometry.setIndex([...Array(RAYS + 2).keys(), 0]);
  const fanEdge = new Line(edgeGeometry, fanEdgeInk);
  fan.add(fanEdge);
  fan.frustumCulled = false;
  fanEdge.frustumCulled = false;
  fan.visible = false;
  report.add(new Mesh(reportRing, ink.report));
  report.visible = false;
  object.add(points, radii, fan, report);
  object.position.y = LIFT_M;

  let map = null, cells = null, search = null, incidents = [], hidden = false;
  let pointsKey = "", radiiKey = "";
  const at = new Vector3();
  const ringsMade = []; // the find rings' own geometries (a fixed width at any radius), freed with them

  function clear(group) {
    while (group.children.length) group.remove(group.children[0]);
  }

  // Is the cell under (x, y) in the way? Off the map counts as in the way.
  function blocks(x, y) {
    const { width: W, height: H, resolution: res, origin: [ox, oy] } = map;
    const c = Math.floor((x - ox) / res), r = H - 1 - Math.floor((y - oy) / res);
    return c < 0 || r < 0 || c >= W || r >= H || cells[r * W + c] === 2;
  }

  function drawPoints() {
    const s = hidden ? null : search, marks = viewpointMarks(s);
    const key = marks.length ? JSON.stringify([s.points, marks]) : "";
    if (key === pointsKey) return;
    pointsKey = key;
    clear(points);
    marks.forEach((kind, i) => {
      if (!kind) return;
      const m = new Mesh(kind === "done" ? dot : ring, ink[kind]);
      m.position.set(s.points[i][0], 0, -s.points[i][1]);
      points.add(m);
    });
  }

  function circle(x, y, radius) {
    const g = new Group(), r = findRadius(radius);
    const edgeGeo = flat(new RingGeometry(r - 0.07, r, 64)), haloGeo = flat(new RingGeometry(r + 0.2, r + 0.26, 64));
    ringsMade.push(edgeGeo, haloGeo);
    const fill = new Mesh(unitDisc, ink.findFill), halo = new Mesh(haloGeo, ink.findHalo);
    fill.scale.set(r, 1, r);
    halo.userData.halo = true; // grows with the camera's distance (update), so the find stays seen from far
    g.add(fill, new Mesh(edgeGeo, ink.find), halo);
    g.position.set(x, 0, -y);
    return g;
  }

  // The rings: each incident with a radius, and the search's find until it is an incident.
  function drawRadii() {
    const shown = hidden ? [] : incidents.filter((i) => typeof i.radius === "number" && i.radius > 0).map((i) => [i.x, i.y, i.radius]);
    const f = !hidden && search && search.find && !search.reported ? search.find : null;
    if (f) shown.push([f.x, f.y, f.radius]);
    const key = JSON.stringify(shown);
    if (key === radiiKey) return;
    radiiKey = key;
    clear(radii);
    for (const g of ringsMade.splice(0)) g.dispose();
    for (const [x, y, r] of shown) radii.add(circle(x, y, r));
  }

  function drawReport() {
    const on = !hidden && showsReport(search);
    report.visible = on;
    if (on) report.position.set(search.report_to.x, 0, -search.report_to.y);
  }

  return {
    object,

    setMap(nextMap, nextCells) {
      map = nextMap && nextCells ? nextMap : null;
      cells = map ? nextCells : null;
    },

    // The twin's "search" report, or null. hide: the real robot is shown, not the twin.
    setSearch(next, hide = false) {
      search = next || null;
      hidden = hide;
      if (!(!hidden && isLooking(search))) fan.visible = false;
      drawPoints();
      drawRadii();
      drawReport();
    },

    setIncidents(list) {
      incidents = list || [];
      drawRadii();
    },

    // Each frame: the fan from where the robot is drawn. True when it is shown.
    setRobot(pose) {
      const on = !!(pose && !hidden && map && cells && isLooking(search));
      fan.visible = on;
      if (!on) return false;
      const far = search.see_m || 4, half = ((search.hfov_deg || 90) * Math.PI) / 360, step = map.resolution * STEP_FACTOR;
      const p = fanGeometry.attributes.position.array;
      p[0] = pose.x; p[1] = 0; p[2] = -pose.y;
      for (let i = 0; i <= RAYS; i++) {
        const a = pose.yaw - half + (2 * half * i) / RAYS, dx = Math.cos(a), dy = Math.sin(a);
        const d = rayLength((t) => blocks(pose.x + dx * t, pose.y + dy * t), far, step);
        p[3 * (i + 1)] = pose.x + dx * d;
        p[3 * (i + 1) + 1] = 0;
        p[3 * (i + 1) + 2] = -(pose.y + dy * d);
      }
      fanGeometry.attributes.position.needsUpdate = true;
      fanGeometry.computeBoundingSphere();
      return true;
    },

    // Before each picture: a find's halo grows a little far away, as the path's goal mark does (marks.js).
    update(camera) {
      for (const g of radii.children) {
        const k = Math.min(3, Math.max(1, camera.position.distanceTo(g.getWorldPosition(at)) / 12));
        for (const m of g.children) if (m.userData.halo) m.scale.setScalar(k);
      }
    },

    dispose() {
      for (const g of [ring, dot, reportRing, unitDisc, fanGeometry, edgeGeometry, ...ringsMade]) g.dispose();
      for (const m of [...Object.values(ink), fanEdgeInk]) m.dispose();
    },
  };
}
