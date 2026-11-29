// "Ways out" on the floor: the arrows of an evacuation plan (state.evac, from evac/), flat arrows toward the
// nearest exit by walking. One mesh for all of them, one draw call; drawn again only when the arrows or the layer
// change (update() always says -1: nothing here moves, so the scene rests and reduced motion has nothing to stop).
//
// Each arrow is about ARROW_PX on the screen, kept between MIN_M and MAX_M on the floor: readable from the whole
// building and not a blot from a room. Lifted LIFT_M: over the floor, its walkable tint and the rooms' outlines,
// under a walk's path; the signs and labels are HTML over all of it. The walls hide them (depth test) in 3D.
// Colour: the evacuation green of the signs in the light look (--evac-arrow, #00A651 when no look names it); the
// ops look names a quiet grey (ops.css): colour there is for what needs the operator.

import { BufferAttribute, BufferGeometry, Mesh, ShaderMaterial } from "three";
import { state, on } from "../../state.js";
import { rgbOf } from "../util.js";

const ARROW_PX = 15;
const MIN_M = 0.5, MAX_M = 1.1;  // the arrows are SPACING_M (3 m) apart: at most this big they never touch
const LIFT_M = 0.01;
const ALPHA = 0.9;

// An arrow pointing along +x, one unit long, centred: a head and a short shaft, 3 triangles. A plain chevron read as a
// corner bracket when it pointed along a diagonal; an arrow reads the same at any turn, as on a building's plan.
const SHAPE = [[0.5, 0], [0.02, 0.34], [0.02, -0.34], [0.03, 0.11], [-0.5, 0.11], [-0.5, -0.11], [0.03, -0.11]];
const TRIS = [0, 1, 2, 3, 4, 5, 3, 5, 6];

const VERTEX = /* glsl */ `
  attribute vec2 corner;
  attribute vec2 dir;
  uniform float uPx;
  uniform float uScale;
  void main() {
    vec4 eye = modelViewMatrix * vec4(position, 1.0);
    float size = clamp(uPx * -eye.z / uScale, ${MIN_M.toFixed(2)}, ${MAX_M.toFixed(2)});
    vec2 d = normalize(dir);
    // map (dx, dy) on the floor is three (dx, -dy): the corner turned to face d, in the map's frame, then to three's.
    vec2 m = vec2(corner.x * d.x - corner.y * d.y, corner.x * d.y + corner.y * d.x) * size;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position + vec3(m.x, 0.0, -m.y), 1.0);
  }`;
const FRAGMENT = /* glsl */ `
  uniform vec3 uColour;
  uniform float uAlpha;
  void main() { gl_FragColor = vec4(uColour, uAlpha); }`;

function arrowMesh(arrows) {
  const n = arrows.length / 4, V = SHAPE.length;
  const position = new Float32Array(n * V * 3), corner = new Float32Array(n * V * 2), dir = new Float32Array(n * V * 2);
  const index = new (n * V > 65535 ? Uint32Array : Uint16Array)(n * TRIS.length);
  for (let a = 0; a < n; a++) {
    const x = arrows[a * 4], y = arrows[a * 4 + 1], dx = arrows[a * 4 + 2], dy = arrows[a * 4 + 3];
    for (let v = 0; v < V; v++) {
      const o = a * V + v;
      position.set([x, LIFT_M, -y], o * 3);
      corner.set(SHAPE[v], o * 2);
      dir.set([dx, dy], o * 2);
    }
    for (let t = 0; t < TRIS.length; t++) index[a * TRIS.length + t] = a * V + TRIS[t];
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new BufferAttribute(position, 3));
  g.setAttribute("corner", new BufferAttribute(corner, 2));
  g.setAttribute("dir", new BufferAttribute(dir, 2));
  g.setIndex(new BufferAttribute(index, 1));
  return g;
}

export function createEvacFx({ requestRender }) {
  const material = new ShaderMaterial({
    vertexShader: VERTEX, fragmentShader: FRAGMENT, transparent: true, depthWrite: false,
    uniforms: { uPx: { value: ARROW_PX }, uScale: { value: 1000 }, uColour: { value: rgbOf("--evac-arrow", "#00A651") }, uAlpha: { value: ALPHA } },
  });
  const object = new Mesh(new BufferGeometry(), material);
  object.name = "evac";
  object.frustumCulled = false;
  object.renderOrder = 1; // after the floor and its tint, which are transparent too
  object.visible = false;
  let shown = null;

  function refresh() {
    const e = state.evac;
    if (e !== shown) {
      shown = e;
      object.geometry.dispose();
      object.geometry = e && e.arrows.length ? arrowMesh(e.arrows) : new BufferGeometry();
    }
    object.visible = state.layers.evac === true && !!(e && e.arrows.length);
    requestRender();
  }
  const off = [on("evac", refresh), on("layers", refresh)];
  refresh();

  return {
    object,
    update(camera, heightPx, ratio) {
      if (!object.visible) return -1;
      material.uniforms.uScale.value = heightPx / (2 * Math.tan((camera.fov * Math.PI) / 360));
      material.uniforms.uPx.value = ARROW_PX * ratio;
      return -1;
    },
    dispose() {
      off.forEach((stop) => stop());
      object.geometry.dispose();
      material.dispose();
    },
    // For browser checks: how many arrows, and whether they show.
    probe: () => ({ evac: true, shown: object.visible, arrows: shown ? shown.arrows.length / 4 : 0, exits: shown ? shown.exits : 0, ms: shown ? shown.ms : null }),
  };
}
