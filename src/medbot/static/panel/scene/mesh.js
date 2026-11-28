// The scanned space as a solid model: the surfaces of the scan as lit
// triangles, so it reads as a place and not as a cloud of points.
//
// The file is made by scripts/scan-to-mesh.py and lies beside the map
// (docs/mapping.md §6): a GLB in the map's frame as glTF writes it, y up,
// which is three's own frame: map (x, y, z) is (x, z, -y). Its facts say
// where the triangles under the ceiling end, so the ceiling is left out by
// drawing a prefix, as the cloud does.
//
// The look: the scan's own colours, which hold the room's real light, with
// the corners darkened a little (the file's ambient occlusion) and a soft
// light from above, so walls, tables and people have a shape. With the
// Colour layer off the same surfaces are drawn in one pale tone: a clay
// model of the place. A surface seen from behind (a wall from outside the
// room) is drawn half-way to that tone: the scan saw one side only.

import { CanvasTexture, DoubleSide, Group, LinearMipmapLinearFilter, Mesh, ShaderMaterial, Vector3 } from "three";
import { readGlb } from "./glb.js";
import { rgbOf, mix } from "./util.js";
import { FLOOR_CUT_M } from "./cloud.js";

const VERTEX = /* glsl */ `
  #ifdef HAS_COLOUR
    attribute vec3 color;
  #endif
  #ifdef HAS_AO
    attribute float ao;
  #endif
  uniform float uFlat;       // under this height a point is pressed to the floor: the scan's floor is a few centimetres of bumps
  varying vec3 vColour;
  varying float vAo;
  varying vec3 vNormal;
  varying vec3 vPlace;
  varying float vHeight;
  varying vec2 vUv;
  void main() {
    vec4 world = modelMatrix * vec4(position, 1.0);
    vHeight = world.y;                               // the scan's own height: what the cuts look at
    // Pressed nearly flat, not all to one height: what lay over the floor still lies over it. The floor's
    // tint (floor.js, TINT_LIFT_M) lies a hair above the highest of it.
    if (world.y < uFlat) world.y = 0.004 + 0.05 * (world.y - uFlat);
    vPlace = world.xyz;
    gl_Position = projectionMatrix * viewMatrix * world;
    #ifdef HAS_NORMAL
      vNormal = mat3(modelMatrix) * normal;          // the file's node only moves and scales evenly
    #endif
    #ifdef HAS_COLOUR
      // glTF's vertex colours are linear light; the screen wants sRGB.
      vColour = mix(color * 12.92, 1.055 * pow(color, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, color));
    #else
      vColour = vec3(1.0);
    #endif
    #ifdef HAS_AO
      vAo = ao;
    #else
      vAo = 1.0;
    #endif
    #ifdef HAS_PICTURE
      vUv = uv;
    #endif
  }`;

const FRAGMENT = /* glsl */ `
  uniform float uTop;        // above this height: not drawn (the ceiling is off)
  uniform float uScan;       // 1: the scan's colours, 0: the clay tone
  uniform vec3 uClay;
  uniform vec3 uShell;       // a surface seen from behind
  uniform float uBack;       // how much of that tone it gets, 0 to 1
  uniform vec3 uSun;         // where the light comes from
  uniform vec3 uLight;       // how much: everywhere, from the sky, from the sun
  uniform float uCorner;     // how dark a closed corner gets, 0 to 1
  #ifdef HAS_PICTURE
    uniform sampler2D uPicture;
  #endif
  varying vec3 vColour;
  varying float vAo;
  varying vec3 vNormal;
  varying vec3 vPlace;
  varying float vHeight;
  varying vec2 vUv;
  void main() {
    if (vHeight > uTop) discard;
    #ifdef HAS_NORMAL
      vec3 n = normalize(vNormal);
    #else
      vec3 n = normalize(cross(dFdx(vPlace), dFdy(vPlace)));   // no normals in the file: each triangle is flat
    #endif
    if (!gl_FrontFacing) n = -n;
    vec3 scan = vColour;
    #ifdef HAS_PICTURE
      scan *= texture2D(uPicture, vUv).rgb;
    #endif
    float light = uLight.x + uLight.y * (0.5 + 0.5 * n.y) + uLight.z * max(dot(n, uSun), 0.0);
    float corner = 1.0 - uCorner * (1.0 - vAo);
    // The scan's colours hold the room's own light already: they get half of the model's.
    vec3 seen = scan * mix(1.0, light, 0.5) * corner;
    vec3 clay = uClay * light * corner * corner;
    vec3 colour = mix(clay, seen, uScan);
    #ifdef ONE_SIDED
      if (!gl_FrontFacing) colour = mix(colour, uShell * (0.86 + 0.14 * light) * corner, uBack);
    #endif
    gl_FragColor = vec4(colour, 1.0);
  }`;

export function createMesh() {
  const object = new Group();
  object.visible = false;
  const paper = rgbOf("--surface", "#FFFFFF"), ink = rgbOf("--text", "#1D1D1F");
  const uniforms = {
    uTop: { value: 1e9 }, uFlat: { value: -1e9 }, uScan: { value: 1 },
    uClay: { value: new Vector3(...mix(paper, ink, 0.1)) },
    uShell: { value: new Vector3(...mix(paper, ink, 0.13)) },
    // As the scene's own sun (index.js): from above, a little from the west and the south.
    uSun: { value: new Vector3(-0.45, 1, 0.3).normalize() },
    uLight: { value: new Vector3(0.62, 0.3, 0.3) },
    uCorner: { value: 0.75 }, uBack: { value: 0.5 },
  };
  let facts = null, parts = [], drawn = 0, serial = 0;

  function drop() {
    for (const part of parts) {
      object.remove(part.mesh);
      part.mesh.geometry.dispose();
      part.mesh.material.uniforms.uPicture?.value?.dispose();
      part.mesh.material.dispose();
    }
    parts = [];
  }

  return {
    object,
    get loaded() { return !!facts; },
    get drawn() { return object.visible ? drawn : 0; }, // how many triangles the last show() asked for

    // The file's bytes and its facts (/api/map/mesh). Throws when the file cannot be read.
    // `changed` is called when a picture of the model arrived later and the scene should draw again.
    load(nextFacts, buffer, changed = () => {}) {
      const made = readGlb(buffer).parts;
      drop();
      const mine = ++serial;
      for (const part of made) {
        const g = part.geometry, defines = {};
        if (g.getAttribute("normal")) defines.HAS_NORMAL = "";
        if (g.getAttribute("color")) defines.HAS_COLOUR = "";
        if (g.getAttribute("ao")) defines.HAS_AO = "";
        // A scan's surface has one side that was seen. A file that says its surfaces have two sides to show gets both.
        if (!part.doubleSided || g.getAttribute("ao")) defines.ONE_SIDED = "";
        const material = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: { ...uniforms }, defines, side: DoubleSide });
        const mesh = new Mesh(g, material);
        mesh.matrixAutoUpdate = false;
        mesh.matrix.copy(part.matrix);
        mesh.frustumCulled = false; // the model is the room: some of it is always in the picture
        object.add(mesh);
        parts.push({ mesh, count: g.index ? g.index.count : g.getAttribute("position").count });
        if (part.picture && g.getAttribute("uv")) {
          part.picture.then((bitmap) => {
            if (mine !== serial) return bitmap.close();
            const texture = new CanvasTexture(bitmap);
            texture.flipY = false;                 // a bitmap cannot be turned at upload; glTF's uv start at the top anyway
            texture.minFilter = LinearMipmapLinearFilter;
            texture.anisotropy = 8;
            material.uniforms.uPicture = { value: texture };
            material.defines.HAS_PICTURE = "";
            material.needsUpdate = true;
            changed();
          }).catch((e) => console.error("a picture of the model did not load", e));
        }
      }
      facts = nextFacts;
    },

    clear() {
      serial++;
      drop();
      object.visible = false;
      facts = null;
    },

    // What to draw now. `flatFloor`: there is a map, so the model's floor is pressed flat under the map's tint.
    show({ on, ceiling, colour, flatFloor }) {
      object.visible = !!(on && facts);
      if (!object.visible) return;
      const top = facts.ceiling_z;
      uniforms.uTop.value = ceiling || !(top > 0) ? 1e9 : top;
      uniforms.uFlat.value = flatFloor ? FLOOR_CUT_M : -1e9;
      uniforms.uScan.value = colour ? 1 : 0;
      // One part and the facts say where the ceiling starts: its triangles are not even sent.
      const below = facts.ranges?.below_ceiling;
      drawn = 0;
      for (const part of parts) {
        const count = !ceiling && parts.length === 1 && below >= 0 ? Math.min(below, part.count) : part.count;
        part.mesh.geometry.setDrawRange(0, count);
        drawn += count / 3;
      }
    },

    dispose() {
      serial++;
      drop();
    },
  };
}
