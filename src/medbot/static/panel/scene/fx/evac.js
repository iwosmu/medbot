// "Ways out" on the floor: the evacuation plan (state.evac, from evac/), alive. Chevrons of light stream along the
// ways out to the nearest exit by walking: from where each arrow of the plan stood, down its way out, joining the
// others into trunks at the doors (evac/field.js flowLines). One mesh for all the lines, one draw call; its geometry
// is made once for each answer of the worker, and only a time (uPhase) changes from picture to picture.
//
// Which way, at a glance: each pulse is a chevron whose tip points at the exit, with its bright front ahead and a
// tail that fades behind it. The pulses run faster and spread apart as they near the exit, and the lines get
// wider and stronger where many join (count) and close to the exit (arc). A line fades in where it starts.
//
// Each line is about LINE_PX wide on the screen, kept between MIN_M and MAX_M on the floor. Lifted LIFT_M: over the
// floor, its walkable tint and the rooms' outlines, under a walk's path; the walls hide it (depth test) in 3D. Where
// a branch meets its trunk the two overlap for a moment: their arcs are the same there, so their pulses coincide.
// Colour: the evacuation green of the signs in the light look (--evac-arrow, #00A651 when no look names it); the
// ops look names a quiet grey (ops.css): colour there is for what needs the operator.
//
// Cost: as paths.js's chevrons, update() asks for a picture every FLOW_MS while the layer shows, never when it is
// off or the tab is hidden. prefers-reduced-motion: the pulses stand still (they still point at the exits).

import { BufferAttribute, BufferGeometry, Mesh, ShaderMaterial } from "three";
import { state, on } from "../../state.js";
import { rgbOf } from "../util.js";

const LINE_PX = 9;
const MIN_M = 0.06, MAX_M = 0.7;  // a line's width on the floor; a trunk is up to TRUNK times that
const TRUNK = 1.9;
const LIFT_M = 0.01;
const FLOW_MS = 24;               // with the wait for the next screen frame, about 30 pictures a second (paths.js)
const FLOW_MPS = 1.7;             // how fast the pulses run at the exit, metres a second; slower farther off (WARP)
const WARP = 1.6, WARP_M = 7;     // far from an exit the pattern is 1 + WARP times denser and slower; WARP_M is how far "near" reaches
const BRIGHT_M = 9;               // the lines are at their strongest within about this of the exit
const TRUNK_LINES = 24;           // a point this many lines run through is a full trunk

const VERTEX = /* glsl */ `
  attribute vec2 edge;
  attribute float side;
  attribute float arc;
  attribute float head;
  attribute float weight;
  uniform float uPx;
  uniform float uScale;
  varying float vArc;
  varying float vHead;
  varying float vSide;
  varying float vWeight;
  varying float vUnit;
  varying float vHalf;
  void main() {
    vec4 eye = modelViewMatrix * vec4(position, 1.0);
    float unit = clamp(0.5 * uPx * -eye.z / uScale, ${(MIN_M / 2).toFixed(3)}, ${(MAX_M / 2).toFixed(3)});
    float half_m = unit * (1.0 + ${(TRUNK - 1).toFixed(2)} * weight);
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position + vec3(edge.x, 0.0, edge.y) * half_m, 1.0);
    vArc = arc;
    vHead = head;
    vSide = side;
    vWeight = weight;
    vUnit = unit;
    vHalf = half_m;
  }`;

// u: the pattern's own measure along a line. It grows as the metres to the exit do, slower near the exit: so with a
// steady uPhase the pulses there run faster and lie farther apart. The pattern runs toward smaller arc: the exit.
const FRAGMENT = /* glsl */ `
  uniform vec3 uColour;
  uniform float uAlpha;
  uniform float uPhase;
  varying float vArc;
  varying float vHead;
  varying float vSide;
  varying float vWeight;
  varying float vUnit;
  varying float vHalf;
  void main() {
    float s = abs(vSide);
    float aa = max(fwidth(vSide), 1e-4);
    float rim = 1.0 - smoothstep(1.0 - 2.0 * aa, 1.0, s);
    float u = vArc + ${WARP.toFixed(2)} * (vArc - ${WARP_M.toFixed(1)} * (1.0 - exp(-vArc / ${WARP_M.toFixed(1)})));
    float sp = max(0.5, 11.0 * vUnit);
    float ph = (u - s * vHalf * 1.5 + uPhase) / sp;   // the middle ahead of the sides: a chevron pointing at the exit
    float f = fract(ph);
    float fw = max(fwidth(ph), 1e-4);
    float tail = 1.0 - smoothstep(0.0, 0.55, f);
    float pulse = smoothstep(0.0, 1.5 * fw, f) * tail * tail;
    float near = exp(-vArc / ${BRIGHT_M.toFixed(1)});
    float strength = mix(0.55, 1.0, max(near, vWeight));
    float lane = 0.13 + 0.12 * vWeight;
    float a = (lane + (1.0 - lane) * pulse) * strength * rim * smoothstep(0.0, 1.5, vHead) * uAlpha;
    if (a < 0.004) discard;
    gl_FragColor = vec4(uColour, a);
  }`;

// The ribbons of all the lines, in one geometry. flow: field.js flowLines' {points [x, y, arc, head, count], lengths}.
function flowMesh(flow) {
  const { points, lengths } = flow, n = points.length / 5;
  const position = new Float32Array(n * 6), edge = new Float32Array(n * 4), side = new Float32Array(n * 2);
  const arc = new Float32Array(n * 2), head = new Float32Array(n * 2), weight = new Float32Array(n * 2);
  let quads = 0;
  for (const l of lengths) quads += Math.max(0, l - 1);
  const index = new (n * 2 > 65535 ? Uint32Array : Uint16Array)(quads * 6);
  let p = 0, q = 0;
  const at = (k) => [points[k * 5], points[k * 5 + 1]];
  for (const l of lengths) {
    for (let k = 0; k < l; k++) {
      const i = p + k, [x, y] = at(i), a = at(Math.max(p, i - 1)), b = at(Math.min(p + l - 1, i + 1));
      // Across the line: square to the way through this point (the points are close and the line smooth: no miter).
      const tx = b[0] - a[0], ty = b[1] - a[1], tl = Math.hypot(tx, ty) || 1, nx = -ty / tl, ny = tx / tl;
      const w = Math.min(1, Math.log2(Math.max(1, points[i * 5 + 4])) / Math.log2(TRUNK_LINES));
      for (let e = 0; e < 2; e++) {
        const o = i * 2 + e, sgn = e ? -1 : 1;
        position.set([x, LIFT_M, -y], o * 3);
        edge.set([nx * sgn, -ny * sgn], o * 2); // map (x, y) on the floor is three (x, -y)
        side[o] = sgn;
        arc[o] = points[i * 5 + 2];
        head[o] = points[i * 5 + 3];
        weight[o] = w;
      }
      if (k) { index.set([i * 2 - 2, i * 2 - 1, i * 2, i * 2 - 1, i * 2 + 1, i * 2], q); q += 6; }
    }
    p += l;
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new BufferAttribute(position, 3));
  g.setAttribute("edge", new BufferAttribute(edge, 2));
  g.setAttribute("side", new BufferAttribute(side, 1));
  g.setAttribute("arc", new BufferAttribute(arc, 1));
  g.setAttribute("head", new BufferAttribute(head, 1));
  g.setAttribute("weight", new BufferAttribute(weight, 1));
  g.setIndex(new BufferAttribute(index, 1));
  return g;
}

const hasFlow = (e) => !!(e && e.flow && e.flow.lengths.length);

export function createEvacFx({ requestRender }) {
  const material = new ShaderMaterial({
    vertexShader: VERTEX, fragmentShader: FRAGMENT, transparent: true, depthWrite: false,
    uniforms: { uPx: { value: LINE_PX }, uScale: { value: 1000 }, uColour: { value: rgbOf("--evac-arrow", "#00A651") }, uAlpha: { value: 0.95 }, uPhase: { value: 0 } },
  });
  const object = new Mesh(new BufferGeometry(), material);
  object.name = "evac";
  object.frustumCulled = false;
  object.renderOrder = 1; // after the floor and its tint, which are transparent too
  object.visible = false;
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let reduced = motion.matches, shown = null, phase = 0, lastNow = 0;

  function refresh() {
    const e = state.evac;
    if (e !== shown) {
      shown = e;
      object.geometry.dispose();
      object.geometry = hasFlow(e) ? flowMesh(e.flow) : new BufferGeometry();
    }
    object.visible = state.layers.evac === true && hasFlow(e);
    requestRender();
  }
  const onMotion = () => { reduced = motion.matches; refresh(); };
  motion.addEventListener("change", onMotion);
  const off = [on("evac", refresh), on("layers", refresh)];
  refresh();

  return {
    object,
    // Before each picture: how long until the next one, as paths.js. The phase only grows while the pulses run, so a
    // hidden tab or a layer switched off and on again is a stand-still, not a jump.
    update(camera, heightPx, ratio, now = performance.now()) {
      if (!object.visible) { lastNow = 0; return -1; }
      material.uniforms.uScale.value = heightPx / (2 * Math.tan((camera.fov * Math.PI) / 360));
      material.uniforms.uPx.value = LINE_PX * ratio;
      const flowing = !reduced;
      if (flowing && lastNow) phase += (Math.min(now - lastNow, 100) / 1000) * FLOW_MPS;
      lastNow = flowing ? now : 0;
      material.uniforms.uPhase.value = phase;
      return flowing ? FLOW_MS : -1;
    },
    dispose() {
      off.forEach((stop) => stop());
      motion.removeEventListener("change", onMotion);
      object.geometry.dispose();
      material.dispose();
    },
    // For browser checks: how many arrows (the lines' starts) and lines, and whether they show and run.
    probe: () => ({
      evac: true, shown: object.visible, flowing: lastNow > 0, arrows: shown ? shown.arrows.length / 4 : 0,
      lines: hasFlow(shown) ? shown.flow.lengths.length : 0, exits: shown ? shown.exits : 0, ms: shown ? shown.ms : null,
    }),
  };
}
