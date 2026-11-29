// The simulated mission's map layers, flat on the floor (search.js draws the rest of the search:
// viewpoints, the camera's view, the find's ring, the report point; nothing is drawn by both):
//   - Explore the building's growing map (twin/explore.py), in one scale that steps up with what is
//     known: not seen is the plain floor (nothing drawn), seen by the simulated LiDAR is a faint tint,
//     looked at by the simulated camera a stronger one, and the frontier (where seen meets not seen) a
//     thin bright edge, only while the search runs: after it ends the frontiers mean nothing and go.
//     Walls it found are drawn as seen floor: the model's own walls already show them. The cells are
//     filtered smoothly (no stair steps). GET /api/twin/search/grid, asked again when the search
//     report's explore.grid.rev changes. The layer "Exploration map".
//   - The space's hidden people (state.spacePeople, from the twin's hello), only with the layer
//     "Hidden people" on: purple, green once the search's find is on one of them. The Person
//     (simulation) tags are pins already and are not drawn here.
//   - The simulated walk back's trail (the watchdog's record, recovery.py).
//
// Drawn flat above the walkable floor tint (0.012 m) and under the path line (0.03 m).

import {
  BufferAttribute, BufferGeometry, CircleGeometry, DataTexture, DoubleSide, Group,
  Line, LineBasicMaterial, LinearFilter, Mesh, MeshBasicMaterial, PlaneGeometry,
  RGBAFormat, RingGeometry, SRGBColorSpace, UnsignedByteType,
} from "three";
import { colourOf, rgbOr } from "./util.js";
import { cellTone, isRunning } from "./searchlook.js";

const GRID_LIFT_M = 0.012;
const TRAIL_LIFT_M = 0.036;
const MARK_LIFT_M = 0.022;

// RGBA per cell value (0..4) of GET /api/twin/search/grid. A look may name the colours itself
// (ops.css sets --explore-*, the light look sets none and keeps these); the alphas stay.
const TONES = [
  ["--explore-seen", [10, 132, 255, 0]],        // 0: not seen: nothing drawn. The seen colour, so the smooth edge does not darken
  ["--explore-seen", [10, 132, 255, 60]],       // 1: floor the LiDAR has seen, the camera not looked at yet
  ["--explore-searched", [30, 158, 82, 84]],    // 2: floor the camera has looked at
  ["--explore-seen", [10, 132, 255, 60]],       // 3: a wall it found: drawn as seen floor, the model shows the wall
  ["--explore-frontier", [255, 159, 10, 230]],  // 4: a frontier, while the search runs (cellTone)
];
const palette = () => TONES.map(([name, [r, g, b, a]]) => [...rgbOr(name, [r / 255, g / 255, b / 255]).map((v) => Math.round(v * 255)), a]);

const flat = (geo) => geo.rotateX(-Math.PI / 2);

export function createExploreOverlay(onUpdate) {
  const object = new Group();
  const PALETTE = palette(); // read once, when the scene is built, as every token is

  // Growing map texture plane
  const planeMat = new MeshBasicMaterial({ transparent: true, depthWrite: false, side: DoubleSide });
  const plane = new Mesh(flat(new PlaneGeometry(1, 1)), planeMat);
  plane.position.y = GRID_LIFT_M;
  plane.visible = false;
  object.add(plane);

  // Hidden people markers (preview rings for space.people)
  const peopleGroup = new Group();
  peopleGroup.position.y = MARK_LIFT_M;
  object.add(peopleGroup);
  const ringGeo = flat(new RingGeometry(0.18, 0.27, 28));
  const dotGeo = flat(new CircleGeometry(0.09, 20));
  const matHidden = new MeshBasicMaterial({ color: colourOf("--hazard", "#BF5AF2"), transparent: true, opacity: 0.85, depthWrite: false, side: DoubleSide });
  const matFound = new MeshBasicMaterial({ color: colourOf("--accent", "#1E9E52"), transparent: true, opacity: 0.9, depthWrite: false, side: DoubleSide });

  // Walk-back breadcrumb trail line
  const trailMat = new LineBasicMaterial({ color: colourOf("--warn", "#FF9F0A"), transparent: true, opacity: 0.9 });
  const trailGeo = new BufferGeometry();
  const trailLine = new Line(trailGeo, trailMat);
  trailLine.position.y = TRAIL_LIFT_M;
  trailLine.frustumCulled = false;
  trailLine.visible = false;
  object.add(trailLine);

  let gridRev = -1;
  let gridAsk = 0;
  let hasGrid = false;
  let peopleKey = "";
  let trailKey = "";
  let showExplore = true;
  let showPeople = false;
  let running = false;   // the search is under way: frontiers are drawn
  let lastGrid = null;   // [meta, bytes] of the last grid, painted again when running changes

  function clearGroup(g) {
    while (g.children.length) g.remove(g.children[0]);
  }

  function clearGrid() {
    gridRev = -1;
    hasGrid = false;
    plane.visible = false;
    planeMat.map?.dispose();
    planeMat.map = null;
    lastGrid = null;
  }

  function applyBytes(meta, bytes) {
    const { width: W, height: H, resolution: res, origin: [ox, oy] } = meta;
    if (!W || !H || bytes.length !== W * H) return;
    lastGrid = [meta, bytes];
    let tex = planeMat.map;
    if (!tex || tex.image.width !== W || tex.image.height !== H) {
      tex?.dispose();
      tex = new DataTexture(new Uint8Array(4 * W * H), W, H, RGBAFormat, UnsignedByteType);
      tex.colorSpace = SRGBColorSpace;
      tex.magFilter = LinearFilter; // a smooth edge between cells, for nothing: the GPU filters it
      tex.minFilter = LinearFilter;
      planeMat.map = tex;
      planeMat.needsUpdate = true;
    }
    const data = tex.image.data;
    for (let r = 0; r < H; r++) {
      const out = 4 * (H - 1 - r) * W;
      const row = r * W;
      for (let c = 0; c < W; c++) {
        const rgba = PALETTE[cellTone(bytes[row + c], running)];
        data[out + 4 * c] = rgba[0];
        data[out + 4 * c + 1] = rgba[1];
        data[out + 4 * c + 2] = rgba[2];
        data[out + 4 * c + 3] = rgba[3];
      }
    }
    tex.needsUpdate = true;
    plane.scale.set(W * res, 1, H * res);
    plane.position.set(ox + (W * res) / 2, GRID_LIFT_M, -(oy + (H * res) / 2));
    hasGrid = true;
    plane.visible = showExplore;
    onUpdate?.();
  }

  async function fetchGrid(meta) {
    const ask = ++gridAsk;
    try {
      const r = await fetch("/api/twin/search/grid", { cache: "no-store" });
      if (!r.ok || ask !== gridAsk) return;
      const bytes = new Uint8Array(await r.arrayBuffer());
      if (ask !== gridAsk) return;
      applyBytes(meta, bytes);
    } catch { /* retry on next rev */ }
  }

  function updatePeople(list) {
    const key = showPeople && Array.isArray(list) ? JSON.stringify(list) : "";
    if (key === peopleKey) return;
    peopleKey = key;
    clearGroup(peopleGroup);
    if (!key) {
      onUpdate?.();
      return;
    }
    for (const p of list) {
      const mat = p.found ? matFound : matHidden;
      const g = new Group();
      g.add(new Mesh(ringGeo, mat), new Mesh(dotGeo, mat));
      g.position.set(p.x, 0, -p.y);
      peopleGroup.add(g);
    }
    onUpdate?.();
  }

  function updateTrail(recovery, hidden) {
    const pts = !hidden && recovery && (recovery.enabled || recovery.state !== "drive") && Array.isArray(recovery.trail) ? recovery.trail : [];
    const key = pts.length >= 2 ? JSON.stringify(pts) : "";
    if (key === trailKey) return;
    trailKey = key;
    if (!key) {
      trailLine.visible = false;
      onUpdate?.();
      return;
    }
    const arr = new Float32Array(pts.length * 3);
    for (let i = 0; i < pts.length; i++) {
      arr[3 * i] = pts[i][0];
      arr[3 * i + 1] = 0;
      arr[3 * i + 2] = -pts[i][1];
    }
    trailGeo.setAttribute("position", new BufferAttribute(arr, 3));
    trailGeo.computeBoundingSphere();
    trailLine.visible = true;
    onUpdate?.();
  }

  return {
    object,
    // The twin's search report (state.twin.search) or null, and the space's hidden people [{x, y, name}].
    setSearch(search, people, { visible = true, showHiddenPeople = false, real = false } = {}) {
      showExplore = !!visible && !real;
      showPeople = !!showHiddenPeople && !real;
      const f = search && search.find, list = real ? [] : (people || []).map((p) => ({
        x: p.x, y: p.y, name: p.name,
        // Found: the search's find lies on this person, within its error radius (half a body at least).
        found: !!f && Math.hypot(f.x - p.x, f.y - p.y) <= Math.max(1, f.radius || 0),
      }));
      updatePeople(list);
      const nowRunning = isRunning(search);
      if (nowRunning !== running) {
        running = nowRunning;
        if (lastGrid) applyBytes(...lastGrid); // the frontiers come or go without a new grid
      }
      const grid = search && search.explore && search.explore.grid;
      if (real || !grid) {
        if (hasGrid) {
          clearGrid();
          onUpdate?.();
        }
        return;
      }
      plane.visible = showExplore && hasGrid;
      if (grid.rev !== gridRev) {
        gridRev = grid.rev;
        fetchGrid(grid);
      }
    },
    setRecovery(rec, { real = false } = {}) {
      updateTrail(rec, real);
    },
    clear() {
      clearGrid();
      updatePeople([]);
      updateTrail(null, true);
    },
    dispose() {
      clearGrid();
      clearGroup(peopleGroup);
      plane.geometry.dispose();
      planeMat.dispose();
      ringGeo.dispose();
      dotGeo.dispose();
      matHidden.dispose();
      matFound.dispose();
      trailGeo.dispose();
      trailMat.dispose();
    },
  };
}
