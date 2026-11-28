// The simulated search on the floor (docs/search.md, src/medbot/twin/search.py):
//
//   the viewpoints      small rings: grey where Cerber has looked, green for the next, pale for the rest
//   the camera's view   a pale green fan from the robot, as wide as the ASSUMED field of view and as far
//                       as the search counts on seeing; cut where the map's cells are in the way, as the
//                       twin's own line of sight is. Only while the search walks and looks.
//   the find            a ring of its error radius round the place, in the Injured person's colour
//   the error radius    the same ring round each incident that carries one ("radius", metres)
//   the report point    where Cerber goes back to report: a ring and a dot in the access point's blue
//
// Explore the building has no viewpoints: its growing map and the hidden people are explore.js's layers.
// These are WebGL meshes, so the card's simulated camera view (index.js, setEye) shows them too.
//
// Flat on the floor, as marks.js draws the path. Nothing here with the real robot.

import { BufferAttribute, BufferGeometry, CircleGeometry, DoubleSide, Group, Mesh, MeshBasicMaterial, RingGeometry } from "three";
import { colourOf } from "./util.js";

const LIFT_M = 0.025;          // over the floor's picture, under the path (util.js LIFT.path is 0.03)
const RAYS = 48;               // the fan's rays: enough for a smooth edge, cheap each frame
const STEP_FACTOR = 0.5;       // a ray steps half a cell at a time
const LOOKING = new Set(["starting", "walking", "looking", "facing"]);
const ONGOING = new Set([...LOOKING, "paused"]); // paused: the watchdog has the robot; the viewpoints keep their colours

const flat = (geometry) => geometry.rotateX(-Math.PI / 2);
const soft = (name, fallback, opacity) => new MeshBasicMaterial({ color: colourOf(name, fallback), transparent: true, opacity, depthWrite: false, side: DoubleSide });

export function createSearchMarks() {
  const object = new Group();
  const ink = {
    done: soft("--text-3", "#8E8E93", 0.9),
    next: soft("--accent", "#1E9E52", 1),
    later: soft("--accent", "#1E9E52", 0.45),
    fan: soft("--accent", "#1E9E52", 0.16),
    find: soft("--casualty", "#E07800", 0.95),
    findFill: soft("--casualty", "#E07800", 0.12),
    report: soft("--access-point", "#0A84FF", 1),
  };
  const ring = flat(new RingGeometry(0.1, 0.15, 32));
  const dot = flat(new CircleGeometry(0.05, 20));
  const unitRing = flat(new RingGeometry(0.94, 1, 64)); // scaled to a radius
  const unitDisc = flat(new CircleGeometry(1, 64));

  const points = new Group(), radii = new Group(), report = new Group();
  const fanGeometry = new BufferGeometry();
  fanGeometry.setAttribute("position", new BufferAttribute(new Float32Array(3 * (RAYS + 2)), 3));
  fanGeometry.setIndex([...Array(RAYS)].flatMap((_, i) => [0, i + 1, i + 2]));
  const fan = new Mesh(fanGeometry, ink.fan);
  fan.frustumCulled = false;
  fan.visible = false;
  report.add(new Mesh(ring, ink.report), new Mesh(dot, ink.report));
  report.visible = false;
  object.add(points, radii, fan, report);
  object.position.y = LIFT_M;

  let map = null, cells = null, search = null, incidents = [], hidden = false;
  let pointsKey = "", radiiKey = "";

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
    const s = search, key = s && !hidden ? JSON.stringify([s.points, s.next, s.phase]) : "";
    if (key === pointsKey) return;
    pointsKey = key;
    clear(points);
    if (!key) return;
    s.points.forEach(([x, y], i) => {
      const done = i < s.next || !ONGOING.has(s.phase);
      const m = new Mesh(ring, done ? ink.done : i === s.next ? ink.next : ink.later);
      m.position.set(x, 0, -y);
      points.add(m);
    });
  }

  function circle(x, y, radius) {
    const g = new Group();
    const edge = new Mesh(unitRing, ink.find), fill = new Mesh(unitDisc, ink.findFill);
    edge.scale.set(radius, 1, radius);
    fill.scale.set(radius, 1, radius);
    g.add(fill, edge);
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
    for (const [x, y, r] of shown) radii.add(circle(x, y, r));
  }

  function drawReport() {
    const to = !hidden && search && search.report_to;
    report.visible = !!to;
    if (to) report.position.set(to.x, 0, -to.y);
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
      if (!(search && !hidden && LOOKING.has(search.phase))) fan.visible = false;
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
      const on = !!(pose && search && !hidden && map && cells && LOOKING.has(search.phase));
      fan.visible = on;
      if (!on) return false;
      const far = search.see_m || 4, half = ((search.hfov_deg || 90) * Math.PI) / 360, step = map.resolution * STEP_FACTOR;
      const p = fanGeometry.attributes.position.array;
      p[0] = pose.x; p[1] = 0; p[2] = -pose.y;
      for (let i = 0; i <= RAYS; i++) {
        const a = pose.yaw - half + (2 * half * i) / RAYS, dx = Math.cos(a), dy = Math.sin(a);
        let d = step;
        while (d < far && !blocks(pose.x + dx * d, pose.y + dy * d)) d += step;
        d = Math.min(d, far);
        p[3 * (i + 1)] = pose.x + dx * d;
        p[3 * (i + 1) + 1] = 0;
        p[3 * (i + 1) + 2] = -(pose.y + dy * d);
      }
      fanGeometry.attributes.position.needsUpdate = true;
      fanGeometry.computeBoundingSphere();
      return true;
    },

    dispose() {
      for (const g of [ring, dot, unitRing, unitDisc, fanGeometry]) g.dispose();
      for (const m of Object.values(ink)) m.dispose();
    },
  };
}
