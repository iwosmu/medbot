// The floor: one plane at z = 0 with the map's cells as its picture, and,
// when there is no cloud to show the walls, the cells "in the way" as low
// blocks. So the panel works with any map_server map.
//
// The picture has one pixel for each cell: the robot's reachable area in a
// light green, other floor near white, "in the way" a soft grey, and what
// was never seen in the stage's own colour, so the plane has no edge.

import {
  BoxGeometry, DataTexture, Group, InstancedMesh, LinearFilter, LinearMipmapLinearFilter, Matrix4, Mesh, MeshBasicMaterial,
  MeshLambertMaterial, NearestFilter, PlaneGeometry, RGBAFormat, ShaderMaterial, SRGBColorSpace, UnsignedByteType, Vector3,
} from "three";
import { rgbOf, mix } from "./util.js";

const GLASS = 34;            // of 255: how much of the green lies over the model's floor
const TINT_LIFT_M = 0.006;   // and how high: over the model's floor, which mesh.js presses flat under 0.004 m
export const BLOCK_M = 0.25; // how high a block is: low, so it hides neither the floor behind it nor the robot
const SOFT_M = 0.2;          // the tint's edge is rounded over this far: the mask's stairs become a line
const SOFT_AT = 0.38;        // the share of walkable cells around a point where the tint's edge is drawn (under a half: a strip two cells wide stays)

// The walkable mask as the tint's alpha, its edge made round: each cell says how much of the floor around it is
// walkable (two passes of a box blur), and the shader draws the edge where that share is SOFT_AT. A walkable cell too
// thin to reach that share alone is kept. Only the picture: a click is still tested against the mask itself.
export function softMask(walkable, W, H, radius) {
  const n = W * H, on = new Float32Array(n);
  for (let i = 0; i < n; i++) on[i] = walkable[i] === 2 ? 1 : 0;
  const span = 2 * radius + 1;
  const box = (src, dst, count, step, lines, lineStep) => {
    for (let l = 0; l < lines; l++) {
      const base = l * lineStep;
      let sum = 0;
      for (let k = 0; k < count + radius; k++) {
        if (k < count) sum += src[base + k * step];
        if (k - span >= 0) sum -= src[base + (k - span) * step];
        if (k - radius >= 0) dst[base + (k - radius) * step] = sum / span;
      }
    }
  };
  let a = on, b = new Float32Array(n), c = new Float32Array(n);
  for (let pass = 0; pass < 2; pass++) {
    box(a, b, W, 1, H, W); // along each row
    box(b, c, H, W, W, 1); // along each column
    a = c; c = pass ? c : new Float32Array(n);
  }
  const out = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    const share = on[i] && a[i] < SOFT_AT ? SOFT_AT * 1.2 : a[i];
    out[i] = Math.round(255 * Math.min(1, share / (2 * SOFT_AT)));
  }
  return out;
}

// The tint over a model's floor. The same cells, but their edge is drawn where the picture, read smoothly, is
// half-way between "walkable" and "not": on the cells' own edges along a straight side, and round a corner
// instead of in steps. Over a clean floor a stair of 5 cm squares would be the one ragged thing left.
const TINT_VERTEX = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }`;
const TINT_FRAGMENT = /* glsl */ `
  uniform sampler2D map;
  uniform vec3 uColour;
  uniform float uGlass;     // how much of the colour lies over the floor, 0 to 1
  varying vec2 vUv;
  void main() {
    float share = texture2D(map, vUv).a;                   // 1 inside the walkable area, 0 outside, between at its edge
    float soft = max(fwidth(share), 0.0001);
    gl_FragColor = vec4(uColour, uGlass * smoothstep(0.5 - soft, 0.5 + soft, share));
  }`;

// How strong the tint is: the look's own (--scene-walkable, 0 to 1), else the usual. A dark look with walls all
// round its rooms wants it faint: there the floor is one plate, and the tint only a hint of where the robot can go.
function glassOf() {
  const said = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--scene-walkable"));
  return Number.isFinite(said) ? Math.min(1, Math.max(0, said)) : GLASS / 255;
}

export function createFloor(maxAnisotropy = 1) {
  const object = new Group();
  const picture = new MeshBasicMaterial();
  const plane = new Mesh(new PlaneGeometry(1, 1).rotateX(-Math.PI / 2), picture);
  plane.visible = false;
  object.add(plane);
  const tinted = new ShaderMaterial({
    vertexShader: TINT_VERTEX, fragmentShader: TINT_FRAGMENT, transparent: true, depthWrite: false,
    uniforms: { map: { value: null }, uColour: { value: new Vector3(...rgbOf("--accent", "#1E9E52")) }, uGlass: { value: glassOf() } },
  });
  let blocks = null;      // an InstancedMesh, made when first shown
  let map = null, cells = null, walkable = null, tint = true, glass = false;

  const byte = (c) => Math.round(c * 255);
  const paint = {
    unseen: rgbOf("--stage", "#FAFAFA"),
    floor: rgbOf("--surface", "#FFFFFF"),
    area: rgbOf("--accent-soft", "#E6F5EC"),
    glass: rgbOf("--accent", "#1E9E52"),
    wall: mix(rgbOf("--line", "#E3E3E8"), rgbOf("--text", "#1D1D1F"), 0.1), // a soft grey
  };

  function draw() {
    if (!map || !cells) return;
    const { width: W, height: H } = map;
    const data = picture.map.image.data;
    const soft = glass && tint && walkable ? softMask(walkable, W, H, Math.max(1, Math.round(SOFT_M / map.resolution))) : null;
    for (let r = 0; r < H; r++) {
      // The cells have the top row first; a texture has its first row at the bottom.
      const out = 4 * (H - 1 - r) * W;
      for (let c = 0; c < W && glass; c++) {
        // Over the model's floor: one green everywhere, and how much of it shows says where the robot can go.
        const i = r * W + c;
        data[out + 4 * c] = byte(paint.glass[0]);
        data[out + 4 * c + 1] = byte(paint.glass[1]);
        data[out + 4 * c + 2] = byte(paint.glass[2]);
        data[out + 4 * c + 3] = soft ? soft[i] : 0; // the share itself: how strong the tint is, the shader says (uGlass)
      }
      for (let c = 0; c < W && !glass; c++) {
        const i = r * W + c;
        const colour = cells[i] === 2 ? paint.wall : cells[i] !== 1 ? paint.unseen : tint && walkable && walkable[i] === 2 ? paint.area : paint.floor;
        data[out + 4 * c] = byte(colour[0]);
        data[out + 4 * c + 1] = byte(colour[1]);
        data[out + 4 * c + 2] = byte(colour[2]);
        data[out + 4 * c + 3] = 255;
      }
    }
    picture.map.needsUpdate = true;
  }

  // One block for each run of "in the way" cells in a row: a wall is a few long boxes, not thousands of cubes.
  function build() {
    const { width: W, height: H, resolution: res, origin: [ox, oy] } = map;
    const runs = [];
    for (let r = 0; r < H; r++) {
      for (let c = 0; c < W; c++) {
        if (cells[r * W + c] !== 2) continue;
        const from = c;
        while (c + 1 < W && cells[r * W + c + 1] === 2) c++;
        runs.push([from, c + 1, r]);
      }
    }
    const made = new InstancedMesh(
      new BoxGeometry(1, 1, 1).translate(0, 0.5, 0), // stands on the floor
      new MeshLambertMaterial(),
      Math.max(1, runs.length),
    );
    made.count = runs.length;
    // Half of the grey is the block's own, half comes from the light: the tops are that grey, the sides a little darker, none of them dark.
    const grey = mix(rgbOf("--line", "#E3E3E8"), rgbOf("--text", "#1D1D1F"), 0.08);
    made.material.color.setRGB(...grey, SRGBColorSpace).multiplyScalar(0.5);
    made.material.emissive.setRGB(...grey, SRGBColorSpace).multiplyScalar(0.5);
    const at = new Matrix4();
    runs.forEach(([c0, c1, r], i) => {
      // A hair larger than its cells: two blocks side by side leave no crack for the floor to show through.
      at.makeScale((c1 - c0) * res + 0.002, BLOCK_M, res + 0.002);
      at.setPosition(ox + ((c0 + c1) / 2) * res, 0, -(oy + (H - r - 0.5) * res));
      made.setMatrixAt(i, at);
    });
    made.instanceMatrix.needsUpdate = true;
    made.frustumCulled = false; // the instances are the whole map: three would test only the unit box
    return made;
  }

  function dropBlocks() {
    if (!blocks) return;
    object.remove(blocks);
    blocks.geometry.dispose();
    blocks.material.dispose();
    blocks = null;
  }

  return {
    object,
    get ready() { return !!(map && cells); },

    // A new map and its cells (one byte each, top row first), or null for none.
    setMap(nextMap, nextCells) {
      dropBlocks();
      picture.map?.dispose();
      map = nextMap && nextCells ? nextMap : null;
      cells = map ? nextCells : null;
      walkable = null;
      plane.visible = !!map;
      if (!map) return;
      const { width: W, height: H, resolution: res, origin: [ox, oy] } = map;
      const texture = new DataTexture(new Uint8Array(4 * W * H), W, H, RGBAFormat, UnsignedByteType);
      texture.colorSpace = SRGBColorSpace;
      texture.magFilter = glass ? LinearFilter : NearestFilter; // close by a cell is a clean square: it is what the map knows. As glass: see TINT_FRAGMENT
      texture.minFilter = LinearMipmapLinearFilter; // far away and at a low angle it does not shimmer
      texture.generateMipmaps = true;
      texture.anisotropy = maxAnisotropy;
      picture.map = tinted.uniforms.map.value = texture;
      picture.needsUpdate = true;
      plane.scale.set(W * res, 1, H * res);
      plane.position.set(ox + (W * res) / 2, glass ? TINT_LIFT_M : 0, -(oy + (H * res) / 2));
      draw();
    },

    // The twin's mask (0 not allowed, 1 allowed, 2 the robot's area), or null.
    setWalkable(next) {
      walkable = next;
      draw();
    },

    // The solid model draws its own floor, with the scan's colours. Then this plane is only the tint over it:
    // clear, but for a light green where the robot can go.
    setGlass(on) {
      if (glass === !!on) return;
      glass = !!on;
      plane.material = glass ? tinted : picture;
      plane.position.y = glass ? TINT_LIFT_M : 0;
      if (picture.map) {
        picture.map.magFilter = glass ? LinearFilter : NearestFilter;
        picture.map.needsUpdate = true;
      }
      draw();
    },

    setTint(on) {
      if (tint === !!on) return;
      tint = !!on;
      draw();
    },

    // The blocks stand in for the cloud: shown only when no cloud is drawn.
    showBlocks(on) {
      if (on && map && !blocks) object.add((blocks = build()));
      if (blocks) blocks.visible = !!on;
    },

    // The mask's value under a map point: 2 is where a click can send the robot. 0 outside the map or with no mask.
    walkableAt(x, y) {
      if (!map || !walkable) return 0;
      const c = Math.floor((x - map.origin[0]) / map.resolution);
      const r = map.height - 1 - Math.floor((y - map.origin[1]) / map.resolution);
      return c >= 0 && c < map.width && r >= 0 && r < map.height ? walkable[r * map.width + c] : 0;
    },

    // The part of the map that was seen, as [x0, y0, x1, y1] in metres: what the camera fits. The whole map when nothing was.
    bounds() {
      if (!map) return null;
      const { width: W, height: H, resolution: res, origin: [ox, oy] } = map;
      let c0 = W, c1 = -1, r0 = H, r1 = -1;
      for (let r = 0; cells && r < H; r++) for (let c = 0; c < W; c++) {
        if (!cells[r * W + c]) continue;
        if (c < c0) c0 = c;
        if (c > c1) c1 = c;
        if (r < r0) r0 = r;
        if (r > r1) r1 = r;
      }
      if (c1 < 0) return [ox, oy, ox + W * res, oy + H * res];
      return [ox + c0 * res, oy + (H - 1 - r1) * res, ox + (c1 + 1) * res, oy + (H - r0) * res];
    },

    dispose() {
      dropBlocks();
      picture.map?.dispose();
      picture.dispose();
      tinted.dispose();
      plane.geometry.dispose();
    },
  };
}
