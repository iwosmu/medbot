// Lead to safety on the floor (docs/lead.md, menu/lead.js). One picture (docs/panel/CONTRACTS.md, "One route on the map"):
//
//   the line       one line from Cerber to the exit: the part still to walk. What Cerber has walked is not drawn.
//                  The same line as a walk's path (marks.js), in the same colour; the scene hides the twin's own leg
//                  path while a lead is under way (index.js), so the two never lie side by side.
//   the exit       a ring at the exit point itself: the target, under the exit's sign
//   the person     the led (simulated) person: a small square, not a ring, with a label "Person · 1.6 m behind".
//                  Twin only: the real robot has no such thing. Cerber stays the scene's own footprint ring.
//
// Flat on the floor. The report is the twin's (state.twin.lead) or the real robot's (state.walk.lead).

import { BufferGeometry, CircleGeometry, DoubleSide, GreaterDepth, Group, Mesh, MeshBasicMaterial, PlaneGeometry, RingGeometry, ShaderMaterial, Vector3 } from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import { VERTEX, strip } from "./marks.js";
import { colourOf, rgbOf, mix } from "./util.js";
import { leadLine, personWords, project } from "./fx/geom.js";

const LIFT_M = 0.004;      // the line sits where a walk's path sits (marks.js lifts both by LIFT.path)
const LINE_PX = 5;         // a little wider than a walk's path (4): it is the one route on the map
const LIVE = new Set(["walking", "turning", "looking", "waiting", "not_following", "going_back", "paused"]);

const FRAGMENT = /* glsl */ `
  uniform vec3 uColour;
  uniform float uFrom;      // Cerber is this far along: what is behind it is not drawn
  varying float vAlong;
  void main() {
    if (vAlong < uFrom) discard;
    gl_FragColor = vec4(uColour, 1.0);
  }`;

const flat = (geometry) => geometry.rotateX(-Math.PI / 2);

// Is the lead under way, so that its line is the route on the map? The scene hides the walk's own path then.
export function leadLive(r) {
  return !!(r && LIVE.has(r.state));
}

export function createLeadMarks() {
  const object = new Group();
  object.position.y = LIFT_M;
  const accent = rgbOf("--accent", "#1E9E52");
  const uniforms = () => ({ uPx: { value: LINE_PX }, uScale: { value: 1000 }, uFrom: { value: 0 }, uColour: { value: accent } });
  const lineMaterial = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: uniforms(), side: DoubleSide });
  // Once more, pale, where a wall hides it, as a walk's path.
  const hiddenMaterial = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: uniforms(), side: DoubleSide, depthFunc: GreaterDepth, depthWrite: false });
  hiddenMaterial.uniforms.uColour.value = mix(accent, rgbOf("--stage", "#FAFAFA"), 0.68);
  const line = new Mesh(new BufferGeometry(), lineMaterial), lineHidden = new Mesh(line.geometry, hiddenMaterial);
  line.frustumCulled = lineHidden.frustumCulled = false; // the shader moves the corners
  lineHidden.renderOrder = 1;
  const route = new Group();
  route.add(line, lineHidden);
  route.visible = false;

  const ink = {
    exit: new MeshBasicMaterial({ color: colourOf("--accent", "#1E9E52"), side: DoubleSide }),
    halo: new MeshBasicMaterial({ color: colourOf("--stage", "#FAFAFA"), side: DoubleSide, depthWrite: false }),
    person: new MeshBasicMaterial({ color: colourOf("--sim-person", "#5E5CE6"), side: DoubleSide, depthWrite: false }),
  };
  const exitRing = flat(new RingGeometry(0.3, 0.38, 48));
  const exitDot = flat(new CircleGeometry(0.07, 20));
  const haloSquare = flat(new PlaneGeometry(0.34, 0.34));
  const personSquare = flat(new PlaneGeometry(0.24, 0.24));

  const exit = new Group(), person = new Group();
  exit.add(new Mesh(exitRing, ink.exit), new Mesh(exitDot, ink.exit));
  const halo = new Mesh(haloSquare, ink.halo), body = new Mesh(personSquare, ink.person);
  body.position.y = 0.001;
  halo.renderOrder = 8;
  body.renderOrder = 9;
  person.add(halo, body);
  const labelText = Object.assign(document.createElement("span"), { className: "lead-person__text", textContent: "Person" });
  const labelEl = Object.assign(document.createElement("div"), { className: "lead-person" });
  labelEl.append(Object.assign(document.createElement("i"), { className: "lead-person__mark" }), labelText);
  const label = new CSS2DObject(labelEl);
  label.position.set(0, 0.05, 0);
  person.add(label);
  exit.visible = person.visible = false;
  object.add(route, exit, person);

  const atPerson = new Vector3(), atCerber = new Vector3();
  let report = null, points = null, routeKey = "", cerber = null, personAt = null, words = "";

  function setWords() {
    const next = personAt ? personWords(points, cerber, personAt) : "";
    if (next !== words) { words = next; labelText.textContent = next || "Person"; }
  }
  function setFrom() {
    const from = points && cerber ? project(points, cerber).along : 0;
    lineMaterial.uniforms.uFrom.value = hiddenMaterial.uniforms.uFrom.value = Math.max(0, from - 0.05);
  }

  return {
    object,
    leadLive,

    // The lead report, or null.
    setLead(r) {
      report = r && r.state && r.state !== "idle" ? r : null;
      const on = !!report && Array.isArray(report.path) && report.path.length > 1;
      // Planned: the whole way, from where Cerber stands. Under way: what is still to walk. Done: no line, the exit stays.
      const showLine = on && (report.state === "planned" || LIVE.has(report.state));
      const key = showLine ? JSON.stringify([report.path, report.exit]) : "";
      if (key !== routeKey) {
        routeKey = key;
        points = showLine ? leadLine(report.path, report.exit) : null;
        line.geometry.dispose();
        line.geometry = lineHidden.geometry = points ? strip(points) : new BufferGeometry();
      }
      route.visible = !!points;
      setFrom();
      exit.visible = on && !!report.exit;
      if (exit.visible) exit.position.set(report.exit.x, 0.026, -report.exit.y); // over the floor's picture and the rooms' outlines
      const p = on && report.person && typeof report.person.x === "number" && report.state !== "planned" ? report.person : null;
      personAt = p ? [p.x, p.y] : null;
      person.visible = label.visible = !!p;
      if (p) person.position.set(p.x, 0.032, -p.y);
      setWords();
    },

    // Where Cerber stands now ({x, y}), or null: each frame while it moves. The line starts there.
    setRobot(pose) {
      const next = pose ? [pose.x, pose.y] : null;
      if (next && cerber && Math.hypot(next[0] - cerber[0], next[1] - cerber[1]) < 0.01) return;
      cerber = next;
      if (!report) return;
      setFrom();
      setWords();
    },

    // Before each picture: the line's width in pixels, wherever it is.
    update(camera, heightPx, ratio) {
      // The label on the side of the square away from Cerber, on the screen: it never sits on Cerber's ring.
      if (person.visible) {
        person.getWorldPosition(atPerson).project(camera);
        if (cerber) atCerber.set(cerber[0], 0, -cerber[1]).applyMatrix4(object.matrixWorld).project(camera);
        else atCerber.copy(atPerson).setY(atPerson.y - 1);
        const dx = atPerson.x - atCerber.x, dy = (atPerson.y - atCerber.y) * (heightPx / ratio) / Math.max(1, heightPx / ratio); // NDC, y up
        if (Math.abs(dx) >= Math.abs(dy)) label.center.set(dx >= 0 ? -0.12 : 1.12, 0.5);
        else label.center.set(0.5, dy >= 0 ? 1.6 : -0.6);
      }
      if (!route.visible) return;
      const scale = heightPx / (2 * Math.tan((camera.fov * Math.PI) / 360));
      for (const m of [lineMaterial, hiddenMaterial]) { m.uniforms.uScale.value = scale; m.uniforms.uPx.value = LINE_PX * ratio; }
    },

    // For browser checks.
    probe: () => ({ line: route.visible, from: lineMaterial.uniforms.uFrom.value, exit: exit.visible, person: person.visible, words }),

    dispose() {
      line.geometry.dispose();
      lineMaterial.dispose();
      hiddenMaterial.dispose();
      for (const g of [exitRing, exitDot, haloSquare, personSquare]) g.dispose();
      for (const m of Object.values(ink)) m.dispose();
      labelEl.remove();
    },
  };
}
