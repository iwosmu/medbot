// Lead to safety on the floor (docs/lead.md, menu/lead.js):
//
//   the path       a blue band from Cerber to where it stops, 1.5 m before the exit
//   the legs       a small dot where each leg ends: Cerber stops there and looks back
//   the exit       a green ring with a dot, at the exit point itself
//   the person     the simulated person, a violet disc (twin only: the real robot has no such thing)
//
// Flat on the floor, as search.js draws. The report is the twin's (state.twin.lead) or the real robot's (state.walk.lead).

import { BufferAttribute, BufferGeometry, CircleGeometry, DoubleSide, Group, Mesh, MeshBasicMaterial, RingGeometry } from "three";
import { colourOf } from "./util.js";

const LIFT_M = 0.028;   // over the floor's picture and the search's marks, under the twin's path (util.js LIFT.path is 0.03)
const BAND_M = 0.09;    // the path's width on the floor

const flat = (geometry) => geometry.rotateX(-Math.PI / 2);
const soft = (name, fallback, opacity) => new MeshBasicMaterial({ color: colourOf(name, fallback), transparent: true, opacity, depthWrite: false, side: DoubleSide });

// A band of quads along the points, on the floor (the map's y is three's -z).
function band(points, width) {
  const pos = [], idx = [];
  for (let i = 0; i + 1 < points.length; i++) {
    const [ax, ay] = points[i], [bx, by] = points[i + 1];
    const len = Math.hypot(bx - ax, by - ay);
    if (len < 1e-6) continue;
    const nx = (-(by - ay) / len) * width / 2, ny = ((bx - ax) / len) * width / 2;
    const k = pos.length / 3;
    pos.push(ax + nx, 0, -(ay + ny), ax - nx, 0, -(ay - ny), bx + nx, 0, -(by + ny), bx - nx, 0, -(by - ny));
    idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2);
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new BufferAttribute(new Float32Array(pos), 3));
  g.setIndex(idx);
  return g;
}

function along(path, s) {
  for (let i = 0; i + 1 < path.length; i++) {
    const [ax, ay] = path[i], [bx, by] = path[i + 1], d = Math.hypot(bx - ax, by - ay);
    if (d > 0 && s <= d) return [ax + ((bx - ax) * s) / d, ay + ((by - ay) * s) / d];
    s -= d;
  }
  return path[path.length - 1];
}

export function createLeadMarks() {
  const object = new Group();
  const ink = {
    path: soft("--access-point", "#0A84FF", 0.75),
    leg: soft("--access-point", "#0A84FF", 1),
    exit: soft("--accent", "#1E9E52", 1),
    exitFill: soft("--accent", "#1E9E52", 0.18),
    person: soft("--sim-person", "#5E5CE6", 0.9),
  };
  const legDot = flat(new CircleGeometry(0.07, 20));
  const exitRing = flat(new RingGeometry(0.26, 0.32, 40));
  const exitDisc = flat(new CircleGeometry(0.26, 40));
  const personDisc = flat(new CircleGeometry(0.22, 32));
  const personRing = flat(new RingGeometry(0.26, 0.3, 32));

  const route = new Group(), exit = new Group(), person = new Group();
  exit.add(new Mesh(exitDisc, ink.exitFill), new Mesh(exitRing, ink.exit));
  person.add(new Mesh(personDisc, ink.person), new Mesh(personRing, ink.person));
  exit.visible = person.visible = false;
  object.add(route, exit, person);
  object.position.y = LIFT_M;

  let routeKey = "";
  function clear(group) {
    while (group.children.length) {
      const c = group.children[0];
      if (c.geometry && c.geometry !== legDot) c.geometry.dispose();
      group.remove(c);
    }
  }

  return {
    object,

    // The lead report, or null.
    setLead(r) {
      const on = !!(r && r.state && r.state !== "idle" && Array.isArray(r.path) && r.path.length > 1);
      const showPath = on && !["at_exit", "ended"].includes(r.state);
      const key = showPath ? JSON.stringify([r.path, r.walk_m, r.legs]) : "";
      if (key !== routeKey) {
        routeKey = key;
        clear(route);
        if (showPath) {
          route.add(new Mesh(band(r.path, BAND_M), ink.path));
          for (let k = 1; k <= r.legs; k++) {
            const [x, y] = along(r.path, (r.walk_m * k) / r.legs);
            const m = new Mesh(legDot, ink.leg);
            m.position.set(x, 0.001, -y);
            route.add(m);
          }
        }
      }
      exit.visible = on && !!r.exit;
      if (exit.visible) exit.position.set(r.exit.x, 0, -r.exit.y);
      const p = on && r.person && typeof r.person.x === "number" && r.state !== "planned" ? r.person : null;
      person.visible = !!p;
      if (p) person.position.set(p.x, 0.002, -p.y);
    },

    dispose() {
      clear(route);
      for (const g of [legDot, exitRing, exitDisc, personDisc, personRing]) g.dispose();
      for (const m of Object.values(ink)) m.dispose();
    },
  };
}
