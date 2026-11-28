// The floor from the building plan, not scanned (state.planFloor, docs/places.md): a flat plane a hair over the
// map's floor, drawn only on those cells, pale and hatched. Never the white of scanned floor, and no walls: the
// plan's walls are not measured, so none are drawn. Information only; the twin and a real walk never read it.
//
// The hatch lies on the floor in metres, as lines 45° to the map's axes; where its lines would come closer than a
// few pixels (far away, or the whole building in view) it fades to its mean, so it never shimmers.

import { DataTexture, LinearFilter, Mesh, PlaneGeometry, RedFormat, ShaderMaterial, UnsignedByteType, Vector3 } from "three";
import { bytesAt, rgbOf, mix } from "./util.js";

const LIFT_M = 0.002;    // over the map's floor (0) and under the model's (mesh.js presses it flat under 0.004 m)
const SPACING_M = 0.5;   // between two lines of the hatch

const VERTEX = /* glsl */ `
  varying vec2 vUv;
  varying vec2 vAt;
  void main() {
    vUv = uv;
    vec4 at = modelMatrix * vec4(position, 1.0);
    vAt = vec2(at.x, -at.z); // map metres
    gl_Position = projectionMatrix * viewMatrix * at;
  }`;
const FRAGMENT = /* glsl */ `
  uniform sampler2D map;
  uniform vec3 uFill;
  uniform vec3 uLine;
  uniform float uSpacing;
  varying vec2 vUv;
  varying vec2 vAt;
  void main() {
    float inside = texture2D(map, vUv).r;                     // 1 on the plan's cells, 0 off, between at the edge
    float soft = max(fwidth(inside), 0.0001);
    float a = smoothstep(0.5 - soft, 0.5 + soft, inside);
    if (a <= 0.0) discard;
    float d = (vAt.x + vAt.y) / uSpacing;                     // lines at 45°
    float w = fwidth(d);                                      // one pixel, in spacings
    float edge = abs(fract(d) - 0.5) * 2.0;                   // 1 on a line, 0 half-way between two
    float line = smoothstep(1.0 - 2.5 * w, 1.0 - 0.5 * w, edge);
    float mean = 0.18;                                        // the line's share of the area when too close to see
    line = mix(line, mean, smoothstep(0.12, 0.3, w));
    gl_FragColor = vec4(mix(uFill, uLine, line), a);
  }`;

export function createPlanFloor() {
  const stage = rgbOf("--stage", "#FAFAFA"), text = rgbOf("--text", "#1D1D1F");
  const material = new ShaderMaterial({
    vertexShader: VERTEX, fragmentShader: FRAGMENT, transparent: true, depthWrite: false,
    uniforms: {
      map: { value: null },
      uFill: { value: new Vector3(...mix(stage, text, 0.045)) },
      uLine: { value: new Vector3(...mix(stage, text, 0.2)) },
      uSpacing: { value: SPACING_M },
    },
  });
  const plane = new Mesh(new PlaneGeometry(1, 1).rotateX(-Math.PI / 2), material);
  plane.visible = false;
  plane.renderOrder = -1; // under the path, the routes and the marks
  let floor = null, box = null, ask = 0, on_ = true;

  function show() { plane.visible = !!(floor && material.uniforms.map.value && on_); }

  return {
    object: plane,

    // state.planFloor, or null. Resolves once the cells are in.
    async set(next) {
      const mine = ++ask;
      floor = next;
      box = null;
      material.uniforms.map.value?.dispose();
      material.uniforms.map.value = null;
      show();
      if (!next) return;
      let cells;
      try {
        cells = new Uint8Array(await bytesAt(next.cells));
      } catch (e) {
        return console.error(e);
      }
      if (mine !== ask) return;
      const { width: W, height: H, resolution: res, origin: [ox, oy] } = next;
      if (cells.length !== W * H) return console.error("the plan floor's cells do not fit its map");
      // The cells have the top row first; a texture has its first row at the bottom. 255 on the plan's cells.
      const data = new Uint8Array(W * H);
      let c0 = W, c1 = -1, r0 = H, r1 = -1;
      for (let r = 0; r < H; r++) {
        const out = (H - 1 - r) * W;
        for (let c = 0; c < W; c++) {
          if (!cells[r * W + c]) continue;
          data[out + c] = 255;
          if (c < c0) c0 = c;
          if (c > c1) c1 = c;
          if (r < r0) r0 = r;
          if (r > r1) r1 = r;
        }
      }
      const texture = new DataTexture(data, W, H, RedFormat, UnsignedByteType);
      texture.magFilter = texture.minFilter = LinearFilter; // the edge drawn half-way, as the walkable tint's
      texture.unpackAlignment = 1; // a row of W bytes, W not a multiple of 4
      texture.needsUpdate = true;
      material.uniforms.map.value = texture;
      plane.scale.set(W * res, 1, H * res);
      plane.position.set(ox + (W * res) / 2, LIFT_M, -(oy + (H * res) / 2));
      if (c1 >= 0) box = [ox + c0 * res, oy + (H - 1 - r1) * res, ox + (c1 + 1) * res, oy + (H - r0) * res];
      show();
    },

    setOn(on) { on_ = !!on; show(); },

    // Where the plan's floor is, as [x0, y0, x1, y1] in metres, while it is shown: Fit takes it in too.
    bounds() { return plane.visible ? box : null; },

    dispose() {
      material.uniforms.map.value?.dispose();
      material.dispose();
      plane.geometry.dispose();
    },
  };
}
