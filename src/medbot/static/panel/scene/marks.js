// What lies flat on the floor: the path as a green line with a small goal
// mark, and the robot's footprint, a ring of its radius with a notch for its
// heading. The footprint is the scene's own: it shows what must stay clear
// of everything, under whatever model the robot package draws.
//
// The robot must be found at a glance, in every look and view. So the
// footprint's ring is drawn once more, pale, where a wall hides it (as the
// path is); and when the robot is small in the picture a ring of a fixed
// size on the screen stands around it, over everything.

import {
  BufferAttribute, BufferGeometry, CircleGeometry, Color, DoubleSide, GreaterDepth, Group, Mesh, MeshBasicMaterial, RingGeometry,
  ShaderMaterial, SRGBColorSpace,
} from "three";
import { LIFT, rgbOf, colourOf, mix, clamp } from "./util.js";

const LINE_PX = 4;        // the line's width in CSS pixels, wherever it is in the picture
const LINE_MIN_M = 0.03;  // close by it is a band on the floor at least this wide, not a hair
const LINE_MAX_M = 0.6;
const ROUND = 10;         // triangles in the round cap at each corner
const FIND_PX = 15;       // the finding ring's radius in CSS pixels
const FIND_UNDER_PX = 26; // it comes when the footprint's own radius in the picture is under this many CSS pixels
const FIND_LIFT_M = 0.25; // it stands around the robot's body, not around its feet

// WebGL draws lines one pixel wide. So the line is a strip of triangles
// lying on the floor, and the vertex shader gives it its width: as many
// metres as LINE_PX pixels are at that distance.
export const VERTEX = /* glsl */ `
  attribute vec2 edge;      // which way this corner of the strip is from the path's middle, on the floor
  attribute float along;    // metres from the path's start
  uniform float uPx;
  uniform float uScale;     // pixels for one metre, one metre away
  varying float vAlong;
  void main() {
    vec4 eye = modelViewMatrix * vec4(position, 1.0);
    float half_m = clamp(0.5 * uPx * -eye.z / uScale, ${(LINE_MIN_M / 2).toFixed(3)}, ${(LINE_MAX_M / 2).toFixed(3)});
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position + vec3(edge.x, 0.0, edge.y) * half_m, 1.0);
    vAlong = along;
  }`;
const FRAGMENT = /* glsl */ `
  uniform vec3 uColour;
  uniform float uFrom;      // the robot is this far along: what is behind it is not drawn
  varying float vAlong;
  void main() {
    if (vAlong < uFrom) discard;
    gl_FragColor = vec4(uColour, 1.0);
  }`;

// The strip for a path's points [[x, y], …] in the map's frame. scene/places.js draws its routes with it too.
export function strip(points) {
  const position = [], edge = [], along = [], index = [];
  const put = (p, sx, sy, d) => {
    position.push(p[0], LIFT.path, -p[1]);
    edge.push(sx, -sy); // the map's y is three's -z
    along.push(d);
    return position.length / 3 - 1;
  };
  let d = 0;
  for (let i = 0; i < points.length; i++) {
    const p = points[i];
    // A round cap at each corner closes the gap two straight pieces leave.
    const centre = put(p, 0, 0, d);
    for (let k = 0; k <= ROUND; k++) {
      const a = (2 * Math.PI * k) / ROUND;
      const rim = put(p, Math.cos(a), Math.sin(a), d);
      if (k) index.push(centre, rim - 1, rim);
    }
    const q = points[i + 1];
    if (!q) break;
    const length = Math.hypot(q[0] - p[0], q[1] - p[1]);
    if (length < 1e-9) continue;
    const nx = -(q[1] - p[1]) / length, ny = (q[0] - p[0]) / length; // to the left of the way
    const a = put(p, nx, ny, d), b = put(p, -nx, -ny, d);
    d += length;
    const c = put(q, nx, ny, d), e = put(q, -nx, -ny, d);
    index.push(a, b, c, b, e, c);
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(new Float32Array(position), 3));
  geometry.setAttribute("edge", new BufferAttribute(new Float32Array(edge), 2));
  geometry.setAttribute("along", new BufferAttribute(new Float32Array(along), 1));
  geometry.setIndex(index);
  return geometry;
}

export function createMarks() {
  const object = new Group();
  const accent = rgbOf("--accent", "#1E9E52");

  // --- the path -------------------------------------------------------------
  const uniforms = () => ({ uPx: { value: LINE_PX }, uScale: { value: 1000 }, uFrom: { value: 0 }, uColour: { value: accent } });
  // Both sides: the strip is seen from above only, but which way its triangles wind depends on the path's turns.
  const lineMaterial = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: uniforms(), side: DoubleSide });
  // The same strip once more where a wall hides it, pale: the operator still reads where the path goes.
  const hiddenMaterial = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: uniforms(), side: DoubleSide, depthFunc: GreaterDepth, depthWrite: false });
  hiddenMaterial.uniforms.uColour.value = mix(accent, rgbOf("--stage", "#FAFAFA"), 0.68);
  const line = new Mesh(new BufferGeometry(), lineMaterial), hidden = new Mesh(line.geometry, hiddenMaterial);
  line.frustumCulled = hidden.frustumCulled = false; // the shader moves the corners: three's box would be wrong
  hidden.renderOrder = 1; // after everything that could hide it

  const flat = (geometry) => geometry.rotateX(-Math.PI / 2);
  const goalMaterial = new MeshBasicMaterial({ color: colourOf("--accent", "#1E9E52") });
  const goal = new Group();
  goal.add(new Mesh(flat(new RingGeometry(0.11, 0.16, 40)), goalMaterial), new Mesh(flat(new CircleGeometry(0.05, 24)), goalMaterial));
  const way = new Group();
  way.add(line, hidden, goal);
  way.visible = false;
  object.add(way);

  let points = null, lengths = null, passed = 0; // of the path shown; passed: the piece the robot is on

  // --- the robot's footprint --------------------------------------------------
  const foot = new Group();
  foot.visible = false;
  object.add(foot);
  const footMaterials = [
    new MeshBasicMaterial({ color: colourOf("--accent-soft", "#E6F5EC"), transparent: true, opacity: 0.55, depthWrite: false }),
    new MeshBasicMaterial({ color: colourOf("--accent", "#1E9E52"), transparent: true, opacity: 0.75, depthWrite: false, side: DoubleSide }),
  ];
  // The ring and the notch once more where something hides them, pale: behind a wall the robot's place is still read.
  const footHidden = new MeshBasicMaterial({ color: new Color().setRGB(...mix(accent, rgbOf("--stage", "#FAFAFA"), 0.5), SRGBColorSpace), depthFunc: GreaterDepth, depthWrite: false, side: DoubleSide });
  let footRadius = 0;
  function shapeFoot(radius) {
    if (radius === footRadius) return;
    footRadius = radius;
    const shared = new Set(foot.children.map((mesh) => mesh.geometry));
    for (const geometry of shared) geometry.dispose();
    foot.clear();
    const notch = new BufferGeometry(); // a small arrow head on the ring's front: the map's +x for yaw 0
    notch.setAttribute("position", new BufferAttribute(new Float32Array([radius + 0.11, 0, 0, radius - 0.01, 0, -0.075, radius - 0.01, 0, 0.075]), 3));
    const ring = flat(new RingGeometry(radius - 0.02, radius, 64));
    foot.add(
      new Mesh(flat(new CircleGeometry(radius, 64)), footMaterials[0]),
      new Mesh(ring, footMaterials[1]),
      new Mesh(notch, footMaterials[1]),
      new Mesh(ring, footHidden),
      new Mesh(notch, footHidden),
    );
    foot.children.forEach((mesh, i) => { mesh.renderOrder = 2 + i; });
  }

  // --- the finding ring ---------------------------------------------------------
  // Turned to the camera and sized in pixels, drawn over everything: white under green, so it shows on any ground.
  const find = new Group();
  find.visible = false;
  object.add(find);
  const findMaterials = [
    new MeshBasicMaterial({ color: 0xffffff, transparent: true, depthTest: false, depthWrite: false }),
    new MeshBasicMaterial({ color: colourOf("--accent", "#1E9E52"), transparent: true, depthTest: false, depthWrite: false }),
  ];
  find.add(new Mesh(new RingGeometry(0.74, 1.08, 48), findMaterials[0]), new Mesh(new RingGeometry(0.82, 1, 48), findMaterials[1]));
  find.children.forEach((mesh, i) => { mesh.renderOrder = 20 + i; });

  return {
    object,

    // The last "path" message, or null. `shown`: the path layer is on.
    setPath(path, shown) {
      way.visible = !!(path && shown && path.points && path.points.length > 1);
      if (!path || path.points === points) return;
      points = path.points;
      lengths = [0];
      for (let i = 1; i < points.length; i++) lengths.push(lengths[i - 1] + Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]));
      passed = 0;
      line.geometry.dispose();
      line.geometry = hidden.geometry = strip(points);
      lineMaterial.uniforms.uFrom.value = hiddenMaterial.uniforms.uFrom.value = 0;
      const end = path.goal ? [path.goal.x, path.goal.y] : points[points.length - 1];
      goal.position.set(end[0], LIFT.goal, -end[1]);
    },

    // Where the robot is drawn now: its footprint goes there, and the path behind it goes away.
    setRobot(pose, radius) {
      foot.visible = !!pose;
      if (!pose) return;
      shapeFoot(radius);
      foot.position.set(pose.x, LIFT.footprint, -pose.y);
      foot.rotation.y = pose.yaw;
      if (!way.visible || !points) return;
      // The nearest place on the path, looking only forward from the piece the robot was on.
      let best = Infinity, at = lengths[passed];
      for (let i = passed; i < points.length - 1; i++) {
        const [ax, ay] = points[i], [bx, by] = points[i + 1], len2 = (bx - ax) ** 2 + (by - ay) ** 2;
        const t = len2 ? clamp(((pose.x - ax) * (bx - ax) + (pose.y - ay) * (by - ay)) / len2, 0, 1) : 0;
        const d = Math.hypot(pose.x - ax - t * (bx - ax), pose.y - ay - t * (by - ay));
        if (d < best - 1e-6) { best = d; passed = i; at = lengths[i] + t * Math.sqrt(len2); }
      }
      // The line starts at the footprint's rim, not under the body.
      lineMaterial.uniforms.uFrom.value = hiddenMaterial.uniforms.uFrom.value = at + radius;
    },

    // Before each picture: the line's width follows the drawing buffer, the goal mark grows a little far away.
    update(camera, heightPx, ratio) {
      const scale = heightPx / (2 * Math.tan((camera.fov * Math.PI) / 360));
      for (const m of [lineMaterial, hiddenMaterial]) {
        m.uniforms.uScale.value = scale;
        m.uniforms.uPx.value = LINE_PX * ratio;
      }
      if (way.visible) goal.scale.setScalar(clamp(camera.position.distanceTo(goal.position) / 14, 1, 3));
      // The finding ring: there when the footprint is small in the picture, gone when the robot is large enough to see.
      find.visible = false;
      if (!foot.visible) return;
      find.position.set(foot.position.x, FIND_LIFT_M, foot.position.z);
      const far = camera.position.distanceTo(find.position), px = (footRadius * scale) / Math.max(far, 1e-6) / ratio; // the footprint's radius, in CSS pixels
      const strength = clamp((FIND_UNDER_PX - px) / 6, 0, 1);
      if (!strength) return;
      find.visible = true;
      find.quaternion.copy(camera.quaternion);
      find.scale.setScalar((FIND_PX * ratio * far) / scale);
      for (const m of findMaterials) m.opacity = strength;
    },

    dispose() {
      line.geometry.dispose();
      for (const part of [goal, foot, find]) for (const mesh of part.children) mesh.geometry.dispose();
      for (const m of [lineMaterial, hiddenMaterial, goalMaterial, footHidden, ...footMaterials, ...findMaterials]) m.dispose();
    },
  };
}
