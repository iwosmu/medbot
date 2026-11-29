// The space as a clean model: straight walls with a thickness, a flat
// floor, low solids where things stand in the way. An architect's white
// model of the building, not the scan.
//
// The file is made by scripts/scan-to-model.py and lies beside the map
// (docs/mapping.md §7): a few kilobytes of JSON in the map's frame. All
// solids are built here from it: one geometry, one draw call, no file of
// triangles to load. Map (x, y, z) is three (x, z, -y).
//
// The look: white and near-white, the walls' tops a shade darker so the
// plan reads from above, one soft light from the south-west. Shadows are
// not computed each frame: the shadow of an upright solid on a flat floor
// is its footprint pushed away from the light, so it is drawn once into a
// small picture, blurred, and laid on the floor. It cannot shimmer. The
// same picture holds a soft dark around the building on the ground it
// stands on: the white floor would have no edge on the near-white stage.
//
// The walls are cut at CUT_M, as a doll's house is open at the top, so the
// operator sees into every room. With the Ceiling layer on they stand at
// their full height.

import { BufferAttribute, BufferGeometry, DataTexture, DoubleSide, LinearFilter, LinearMipmapLinearFilter, Mesh, RGBAFormat, ShaderMaterial, ShapeUtils, UnsignedByteType, Vector2, Vector3, Vector4 } from "three";
import { rgbOf, rgbOr, mix } from "./util.js";

export const CUT_M = 1.1;    // where the walls are cut: over the things (1 m at most), under the eye
const SHADE_PX = 24;         // the shadow picture's pixels for one metre
const SHADE_MARGIN_M = 3;    // around the model, so a shadow does not end at the picture's edge
const SOFT_M = 0.14;         // how soft a shadow's edge is
const CORNER_M = 0.3;        // how far the dark at the foot of a wall reaches
const SHADOW = 0.17, CORNER = 0.2;  // how dark each gets, 0 to 1
const HALO_M = 0.7, HALO = 0.1;     // the dark around the building on the ground: how far it reaches, how dark it gets
const GROUND_M = -0.02;             // the ground lies this far under the floor
// The light, in three's frame: from above, a little from the west and the south, as the scene's own sun (index.js).
const SUN = new Vector3(-0.45, 1, 0.3).normalize();

const VERTEX = /* glsl */ `
  attribute vec3 color;
  uniform vec4 uShadeBox;    // x0, z0, 1 / width, 1 / depth of the shadow picture on the floor
  varying vec3 vColour;
  varying vec3 vNormal;
  varying vec2 vShadeUv;
  varying float vHeight;
  varying vec3 vWorld;
  void main() {
    vColour = color;
    vWorld = position;
    vNormal = normal;
    vHeight = position.y;
    vShadeUv = (position.xz - uShadeBox.xy) * uShadeBox.zw;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }`;

const FRAGMENT = /* glsl */ `
  uniform sampler2D uShade;
  uniform vec3 uSun;
  varying vec3 vColour;
  varying vec3 vNormal;
  varying vec2 vShadeUv;
  varying float vHeight;
  varying vec3 vWorld;
  uniform vec4 uFire;        // a fire drill's fire (drill/, scene/fx/drill.js): where, in three's frame, and how bright; w 0: none
  uniform vec3 uFireColour;
  void main() {
    vec3 n = normalize(vNormal);
    float up = step(0.5, n.y);
    // What faces up has all the light. A side has a little less, by how far it is turned from the sun, and
    // less again near the floor, where a wall's foot is in its own corner.
    float side = 0.9 + 0.08 * dot(n.xz, normalize(uSun.xz));
    side *= mix(0.95, 1.0, smoothstep(0.0, 0.45, vHeight));
    float light = mix(side, 1.0, up);
    // The floor (at height 0) carries the drawn shadows, the ground under it the dark around the building.
    if (vHeight < -0.001) light *= texture2D(uShade, vShadeUv).g;
    else if (up > 0.5 && vHeight < 0.001) light *= texture2D(uShade, vShadeUv).r;
    vec3 colour = vColour * light;
    // The fire's warm light on the walls and the floor near it: brighter close by and on what faces it.
    if (uFire.w > 0.0) {
      vec3 to = uFire.xyz - vWorld;
      float r = length(to);
      float face = mix(max(0.2, dot(n, to / max(r, 1e-3))), 1.0, up * 0.6);
      colour = mix(colour, uFireColour, clamp(uFire.w * face / (1.0 + 0.45 * r * r), 0.0, 0.7));
    }
    gl_FragColor = vec4(colour, 1.0);
  }`;

// A blur of a picture of floats, in place: three passes of a box, which is nearly a Gaussian.
function blur(data, width, height, radius) {
  const r = Math.max(1, Math.round(radius)), buffer = new Float32Array(Math.max(width, height));
  const pass = (start, step, count) => {
    for (let i = 0; i < count; i++) buffer[i] = data[start + i * step];
    let sum = 0;
    for (let i = -r; i <= r; i++) sum += buffer[Math.min(count - 1, Math.max(0, i))];
    for (let i = 0; i < count; i++) {
      data[start + i * step] = sum / (2 * r + 1);
      sum += buffer[Math.min(count - 1, i + r + 1)] - buffer[Math.max(0, i - r)];
    }
  };
  for (let n = 0; n < 3; n++) {
    for (let y = 0; y < height; y++) pass(y * width, 1, width);
    for (let x = 0; x < width; x++) pass(x, width, height);
  }
}

// A wall's footprint: its middle line from a to b, t wide. Counter-clockwise, in the map's frame.
function footprint(wall) {
  const [ax, ay] = wall.a, [bx, by] = wall.b, length = Math.hypot(bx - ax, by - ay) || 1;
  const sx = (-(by - ay) / length) * wall.t / 2, sy = ((bx - ax) / length) * wall.t / 2;
  return [[ax - sx, ay - sy], [bx - sx, by - sy], [bx + sx, by + sy], [ax + sx, ay + sy]];
}

export function createModel() {
  const paper = rgbOf("--surface", "#FFFFFF"), line = rgbOf("--line", "#E3E3E8"), ink = rgbOf("--text", "#1D1D1F");
  const paint = {
    floor: rgbOr("--scene-floor", paper),
    wall: rgbOr("--scene-wall", mix(paper, line, 0.12)),          // the walls' sides: white, a breath cooler than the floor
    cut: rgbOr("--scene-wall-top", mix(line, ink, 0.34)),         // where the walls are cut: the plan's line, seen from above
    thing: rgbOr("--scene-thing", mix(paper, line, 0.8)),         // things: a tone under the floor, far paler than the walls' tops: they draw no plan of their own
    thingSide: rgbOr("--scene-thing-side", mix(line, ink, 0.04)),
    ground: rgbOf("--stage", "#FAFAFA"),
  };
  const uniforms = { uShade: { value: null }, uShadeBox: { value: new Vector4(0, 0, 1, 1) }, uSun: { value: SUN }, uFire: { value: new Vector4(0, 0, 0, 0) }, uFireColour: { value: new Vector3(1, 0.55, 0.22) } };
  // Both sides: every solid is closed, so the far side of a face is never seen. It only makes the winding not matter.
  const material = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms, side: DoubleSide });
  const object = new Mesh(new BufferGeometry(), material);
  object.frustumCulled = false; // the model is the building: some of it is always in the picture
  object.visible = false;
  let model = null, built = null, triangles = 0;

  // Everything as one list of triangles, for walls of this height at most.
  function build(cut) {
    const position = [], normal = [], colour = [];
    const put = (x, y, z, nx, ny, nz, c) => { position.push(x, z, -y); normal.push(nx, nz, -ny); colour.push(c[0], c[1], c[2]); };
    // A flat face at height z over an outline with holes, facing up.
    const cap = (outline, holes, z, c) => {
      const all = [outline, ...holes].flat();
      const faces = ShapeUtils.triangulateShape(outline.map((p) => new Vector2(p[0], p[1])), holes.map((h) => h.map((p) => new Vector2(p[0], p[1]))));
      for (const face of faces) {
        const [a, b, d] = face.map((i) => all[i]);
        const turnsLeft = (b[0] - a[0]) * (d[1] - a[1]) - (b[1] - a[1]) * (d[0] - a[0]) > 0;
        for (const p of turnsLeft ? [a, b, d] : [a, d, b]) put(p[0], p[1], z, 0, 0, 1, c);
      }
    };
    // The upright faces under a ring, from the floor to z. Called with whether the ring is a hole: that says which way is out.
    const sides = (ring, z, c) => {
      let area = 0;
      for (let i = 0; i < ring.length; i++) { const p = ring[i], q = ring[(i + 1) % ring.length]; area += p[0] * q[1] - q[0] * p[1]; }
      return (hole) => {
        const out = (area > 0) === !hole ? 1 : -1; // to the right of the way round a counter-clockwise outline
        for (let i = 0; i < ring.length; i++) {
          const p = ring[i], q = ring[(i + 1) % ring.length], length = Math.hypot(q[0] - p[0], q[1] - p[1]);
          if (length < 1e-6) continue;
          const nx = (out * (q[1] - p[1])) / length, ny = (-out * (q[0] - p[0])) / length;
          const corners = out > 0 ? [[p, 0], [q, 0], [q, z], [p, 0], [q, z], [p, z]] : [[q, 0], [p, 0], [p, z], [q, 0], [p, z], [q, z]];
          for (const [at, h] of corners) put(at[0], at[1], h, nx, ny, 0, c);
        }
      };
    };
    // The ground: one sheet in the stage's colour under everything, as large as the shadow picture.
    const g = ground();
    cap([[g.x0, g.y0], [g.x1, g.y0], [g.x1, g.y1], [g.x0, g.y1]], [], GROUND_M, paint.ground);
    for (const f of model.floor) cap(f.outline, f.holes || [], 0, paint.floor);
    for (const t of model.things) {
      const h = Math.min(t.h, cut - 0.1);
      cap(t.outline, t.holes || [], h, paint.thing);
      sides(t.outline, h, paint.thingSide)(false);
      for (const hole of t.holes || []) sides(hole, h, paint.thingSide)(true);
    }
    for (const w of model.walls) {
      const ring = footprint(w), h = Math.min(w.h || model.height, cut);
      cap(ring, [], h, paint.cut);
      sides(ring, h, paint.wall)(false);
    }
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(new Float32Array(position), 3));
    geometry.setAttribute("normal", new BufferAttribute(new Float32Array(normal), 3));
    geometry.setAttribute("color", new BufferAttribute(new Float32Array(colour), 3));
    return geometry;
  }

  // What the shadow picture covers: the model and a margin around it, in whole pixels.
  function ground() {
    const x0 = model.min[0] - SHADE_MARGIN_M, y0 = model.min[1] - SHADE_MARGIN_M;
    const width = Math.ceil((model.max[0] - model.min[0] + 2 * SHADE_MARGIN_M) * SHADE_PX), height = Math.ceil((model.max[1] - model.min[1] + 2 * SHADE_MARGIN_M) * SHADE_PX);
    return { x0, y0, width, height, x1: x0 + width / SHADE_PX, y1: y0 + height / SHADE_PX };
  }

  // The floor's shadows for walls of this height at most, and the dark around the building, as one picture.
  function shade(cut) {
    const { x0, y0, width, height } = ground();
    const canvas = Object.assign(document.createElement("canvas"), { width, height });
    const pen = canvas.getContext("2d", { willReadFrequently: true });
    const trace = (rings, dx, dy) => {
      pen.beginPath();
      for (const ring of rings) {
        ring.forEach((p, i) => pen[i ? "lineTo" : "moveTo"]((p[0] + dx - x0) * SHADE_PX, (p[1] + dy - y0) * SHADE_PX));
        pen.closePath();
      }
      pen.fill("evenodd");
    };
    const solids = [
      ...model.walls.map((w) => ({ rings: [footprint(w)], h: Math.min(w.h || model.height, cut) })),
      ...model.things.map((t) => ({ rings: [t.outline, ...(t.holes || [])], h: Math.min(t.h, cut - 0.1) })),
    ];
    const read = () => {
      const rgba = pen.getImageData(0, 0, width, height).data, out = new Float32Array(width * height);
      for (let i = 0; i < out.length; i++) out[i] = rgba[4 * i] / 255;
      return out;
    };
    const clear = () => { pen.fillStyle = "#000"; pen.fillRect(0, 0, width, height); pen.fillStyle = "#fff"; };
    // 1. The dark at each solid's foot: its footprint, blurred wide.
    clear();
    for (const s of solids) trace(s.rings, 0, 0);
    const corner = read();
    blur(corner, width, height, (CORNER_M * SHADE_PX) / 3);
    // 2. The shadow: each footprint pushed away from the sun, as far as the solid is high. Map y is three's -z.
    clear();
    const perMetre = [-SUN.x / SUN.y, SUN.z / SUN.y]; // where the shadow of a point one metre up falls, in the map's x and y
    for (const s of solids) {
      const steps = Math.max(1, Math.ceil(Math.hypot(perMetre[0], perMetre[1]) * s.h * SHADE_PX));
      for (let k = 0; k <= steps; k++) trace(s.rings, (perMetre[0] * s.h * k) / steps, (perMetre[1] * s.h * k) / steps);
    }
    const shadow = read();
    blur(shadow, width, height, (SOFT_M * SHADE_PX) / 3);
    // 3. The dark around the building: the floor's own shape, blurred wide. Seen only beside the floor: the floor covers the rest.
    clear();
    for (const f of model.floor) trace([f.outline, ...(f.holes || [])], 0, 0);
    const halo = read();
    blur(halo, width, height, (HALO_M * SHADE_PX) / 3);
    // Red: the floor's light. Green: the ground's.
    const data = new Uint8Array(4 * width * height);
    for (let i = 0; i < width * height; i++) {
      data[4 * i] = Math.round(255 * (1 - SHADOW * shadow[i]) * (1 - CORNER * Math.min(1, 2 * corner[i])));
      data[4 * i + 1] = Math.round(255 * (1 - HALO * Math.min(1, 2 * halo[i])));
      data[4 * i + 3] = 255;
    }
    const texture = new DataTexture(data, width, height, RGBAFormat, UnsignedByteType);
    texture.magFilter = LinearFilter;
    texture.minFilter = LinearMipmapLinearFilter; // far away and at a low angle it does not shimmer
    texture.generateMipmaps = true;
    texture.needsUpdate = true;
    // Map (x, y) is three (x, -y): the picture's rows go up with the map's y, so down with three's z.
    return { texture, box: new Vector4(x0, -y0, 1 / (width / SHADE_PX), -1 / (height / SHADE_PX)) };
  }

  function rebuild(cut) {
    object.geometry.dispose();
    uniforms.uShade.value?.dispose();
    object.geometry = build(cut);
    const made = shade(cut);
    uniforms.uShade.value = made.texture;
    uniforms.uShadeBox.value = made.box;
    triangles = object.geometry.getAttribute("position").count / 3;
    built = cut;
  }

  return {
    object,
    get loaded() { return !!model; },
    get drawn() { return object.visible ? triangles : 0; }, // how many triangles the last show() asked for
    get facts() { return model; },

    // A fire drill's light (scene/fx/drill.js): map (x, y), height z, brightness k (0: none).
    setFire(x, y, z, k) { uniforms.uFire.value.set(x, z, -y, k); },

    // The model as /api/map/model gives it. Throws when it cannot be built.
    load(next) {
      const before = model;
      model = next;
      try {
        rebuild(CUT_M);
      } catch (e) {
        model = before;
        built = null;
        throw e;
      }
    },

    clear() {
      object.geometry.dispose();
      object.geometry = new BufferGeometry();
      uniforms.uShade.value?.dispose();
      uniforms.uShade.value = null;
      object.visible = false;
      model = built = null;
    },

    // What to draw now. `full`: the walls at their full height, not cut.
    show({ on, full }) {
      object.visible = !!(on && model);
      if (!object.visible) return;
      const cut = full ? Math.max(model.height, CUT_M) : CUT_M;
      if (cut !== built) rebuild(cut);
    },

    dispose() {
      object.geometry.dispose();
      uniforms.uShade.value?.dispose();
      material.dispose();
    },
  };
}
