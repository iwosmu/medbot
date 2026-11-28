// The scanned space: all points in one THREE.Points, one draw call.
//
// The file (CONTRACTS.md §2) is ordered so that a prefix of it is a thinner
// cloud: [0, coarse) one point for each 0.12 m, [0, medium) one for each
// 0.06 m, [0, below_ceiling) all under the ceiling, [0, count) all. So the
// viewer never sorts and never builds a second buffer: it changes how many
// points it draws. While the camera moves that is `medium`, drawn larger so
// the walls stay closed; when it rests, all.

import { BufferAttribute, BufferGeometry, Points, ShaderMaterial } from "three";
import { rgbOf, mix } from "./util.js";

const BYTES = 9;           // x, y, z as uint16, then red, green, blue as uint8
const COVER = 1.7;         // a point is drawn this much wider than the points are apart, so a surface is closed
const MEDIUM_M = 0.06;     // how far apart the points of [0, medium) are
const MIN_PX = 1.25;       // CSS pixels: far away a point never gets thinner than this
const MAX_PX = 12;         // and close by never larger: a wall stays closed from about 2.5 m, and nearer it is dots, not tiles
const LIFT = 0.14;         // the scan's colours go this far towards white, so they sit well on the bright stage
// Under this height the points are not drawn when there is a floor picture:
// the plane shows the floor, clean, with the walkable tint. A scan's floor
// is a few centimetres of noise that would cover it in speckles.
export const FLOOR_CUT_M = 0.07;

// The file's bytes as what three draws: positions in three's frame, once.
export function decodeCloud(buffer, facts) {
  const n = facts.count;
  if (buffer.byteLength !== n * BYTES) throw new Error("the points file has " + buffer.byteLength + " bytes; " + n + " points take " + n * BYTES);
  const position = new Float32Array(n * 3);
  const [x0, y0, z0] = facts.min;
  const sx = (facts.max[0] - x0) / 65535, sy = (facts.max[1] - y0) / 65535, sz = (facts.max[2] - z0) / 65535;
  // The file is little-endian. So is every machine a browser runs on today; the other branch is for the one that is not.
  if (new Uint8Array(new Uint16Array([1]).buffer)[0] === 1) {
    const q = new Uint16Array(buffer, 0, n * 3);
    for (let i = 0; i < n * 3; i += 3) {
      position[i] = x0 + q[i] * sx;            // map (x, y, z) is three (x, z, -y)
      position[i + 1] = z0 + q[i + 2] * sz;
      position[i + 2] = -(y0 + q[i + 1] * sy);
    }
  } else {
    const q = new DataView(buffer);
    for (let i = 0; i < n * 3; i += 3) {
      position[i] = x0 + q.getUint16(2 * i, true) * sx;
      position[i + 1] = z0 + q.getUint16(2 * i + 4, true) * sz;
      position[i + 2] = -(y0 + q.getUint16(2 * i + 2, true) * sy);
    }
  }
  return { position, colour: new Uint8Array(buffer, n * 6, n * 3) };
}

const VERTEX = /* glsl */ `
  attribute vec3 rgb;
  uniform float uSize;      // metres
  uniform float uScale;     // pixels for one metre, one metre away
  uniform float uMinPx;
  uniform float uMaxPx;
  uniform float uCut;       // under this height: not drawn
  uniform float uTop;       // the height where the tone is darkest
  uniform float uScan;      // 1: the scan's colours, 0: the tone
  uniform vec3 uLow;
  uniform vec3 uHigh;
  varying vec3 vColour;
  void main() {
    vec4 eye = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * eye;
    gl_PointSize = clamp(uSize * uScale / -eye.z, uMinPx, uMaxPx);
    vec3 tone = mix(uLow, uHigh, clamp(position.y / uTop, 0.0, 1.0));
    vColour = mix(tone, mix(rgb, vec3(1.0), ${LIFT.toFixed(2)}), uScan);
    if (position.y < uCut) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);   // outside the picture
  }`;

// Square points, no discard: the graphics card can drop hidden points before it shades them.
const FRAGMENT = /* glsl */ `
  varying vec3 vColour;
  void main() { gl_FragColor = vec4(vColour, 1.0); }`;

export function createCloud() {
  const material = new ShaderMaterial({
    vertexShader: VERTEX,
    fragmentShader: FRAGMENT,
    uniforms: {
      uSize: { value: 0.05 }, uScale: { value: 1000 }, uMinPx: { value: MIN_PX }, uMaxPx: { value: MAX_PX },
      uCut: { value: -1e9 }, uTop: { value: 2.2 }, uScan: { value: 1 },
      // Without the scan's colours: one soft grey, darker with height, so the tops of the walls draw the plan.
      uLow: { value: mix(rgbOf("--line", "#E3E3E8"), rgbOf("--text-3", "#A1A1A6"), 0.3) },
      uHigh: { value: mix(rgbOf("--text-3", "#A1A1A6"), rgbOf("--text-2", "#6E6E73"), 0.55) },
    },
  });
  const object = new Points(new BufferGeometry(), material);
  object.frustumCulled = false; // the cloud is the room: some of it is always in the picture
  object.visible = false;
  let facts = null, drawn = 0;

  return {
    object,
    get loaded() { return !!facts; },
    get drawn() { return object.visible ? drawn : 0; }, // how many points the last show() asked for

    // The file's bytes and its facts (state.cloud). Throws when they do not fit.
    load(nextFacts, buffer) {
      const { position, colour } = decodeCloud(buffer, nextFacts);
      object.geometry.dispose();
      object.geometry = new BufferGeometry();
      object.geometry.setAttribute("position", new BufferAttribute(position, 3));
      object.geometry.setAttribute("rgb", new BufferAttribute(colour, 3, true));
      facts = nextFacts;
      material.uniforms.uTop.value = Math.max(0.5, facts.ceiling_z ?? facts.max[2]);
    },

    clear() {
      object.geometry.dispose();
      object.geometry = new BufferGeometry();
      object.visible = false;
      facts = null;
    },

    // The drawing buffer changed: its height in pixels, the camera's angle, the pixel ratio.
    resize(heightPx, fovDeg, ratio) {
      material.uniforms.uScale.value = heightPx / (2 * Math.tan((fovDeg * Math.PI) / 360));
      material.uniforms.uMinPx.value = MIN_PX * ratio;
      material.uniforms.uMaxPx.value = MAX_PX * ratio;
    },

    // What to draw now. `thin`: the camera moves (or the frames are slow), draw the medium prefix.
    show({ on, thin, ceiling, colour, floorCut }) {
      object.visible = !!(on && facts);
      if (!object.visible) return;
      const ranges = facts.ranges || {};
      const all = ceiling ? facts.count : ranges.below_ceiling ?? facts.count;
      const some = Math.min(all, ranges.medium ?? all);
      drawn = thin ? some : all;
      object.geometry.setDrawRange(0, drawn);
      const apart = facts.voxel > 0 ? facts.voxel : 0.03;
      material.uniforms.uSize.value = COVER * (thin && some < all ? Math.max(apart, MEDIUM_M) : apart);
      material.uniforms.uScan.value = colour ? 1 : 0;
      material.uniforms.uCut.value = floorCut ? FLOOR_CUT_M : -1e9;
    },

    dispose() {
      object.geometry.dispose();
      material.dispose();
    },
  };
}
