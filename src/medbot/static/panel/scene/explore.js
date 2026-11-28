// 3D floor overlay for unified simulation features on /panel:
//   - Automated exploration growing map (unknown, LiDAR-seen 4 m, camera-searched 3 m,
//     discovered walls, active frontiers) fetched from /api/twin/explore/grid
//   - Optional hidden-people preview rings (space.people)
//   - Simulated link-loss walk-back 10 s breadcrumb trail
//
// Drawn flat above the walkable floor tint (0.012 m) and under the path line (0.03 m).

import {
  BufferAttribute, BufferGeometry, CircleGeometry, DataTexture, DoubleSide, Group,
  Line, LineBasicMaterial, Mesh, MeshBasicMaterial, NearestFilter, PlaneGeometry,
  RGBAFormat, RingGeometry, SRGBColorSpace, UnsignedByteType,
} from "three";
import { colourOf } from "./util.js";

const GRID_LIFT_M = 0.012;
const TRAIL_LIFT_M = 0.036;
const MARK_LIFT_M = 0.022;

// RGBA per cell value (0..4) of GET /api/twin/explore/grid
const PALETTE = [
  [142, 142, 147, 72],   // 0: unknown (soft fog so unseen areas stand out)
  [10, 132, 255, 86],    // 1: LiDAR-seen floor, not yet camera-searched (3-4 m)
  [30, 158, 82, 92],     // 2: camera-searched floor (<= 3 m)
  [29, 29, 31, 185],     // 3: discovered wall
  [255, 159, 10, 225],   // 4: active frontier
];

const flat = (geo) => geo.rotateX(-Math.PI / 2);

export function createExploreOverlay(onUpdate) {
  const object = new Group();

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

  function clearGroup(g) {
    while (g.children.length) g.remove(g.children[0]);
  }

  function clearGrid() {
    gridRev = -1;
    hasGrid = false;
    plane.visible = false;
    planeMat.map?.dispose();
    planeMat.map = null;
  }

  function applyBytes(meta, bytes) {
    const { width: W, height: H, resolution: res, origin: [ox, oy] } = meta;
    if (!W || !H || bytes.length !== W * H) return;
    let tex = planeMat.map;
    if (!tex || tex.image.width !== W || tex.image.height !== H) {
      tex?.dispose();
      tex = new DataTexture(new Uint8Array(4 * W * H), W, H, RGBAFormat, UnsignedByteType);
      tex.colorSpace = SRGBColorSpace;
      tex.magFilter = NearestFilter;
      tex.minFilter = NearestFilter;
      planeMat.map = tex;
      planeMat.needsUpdate = true;
    }
    const data = tex.image.data;
    for (let r = 0; r < H; r++) {
      const out = 4 * (H - 1 - r) * W;
      const row = r * W;
      for (let c = 0; c < W; c++) {
        const rgba = PALETTE[bytes[row + c]] || PALETTE[0];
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
      const r = await fetch("/api/twin/explore/grid", { cache: "no-store" });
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
    setExplore(exp, { visible = true, showHiddenPeople = false, real = false } = {}) {
      showExplore = !!visible && !real;
      showPeople = !!showHiddenPeople && !real;
      if (real || !exp || !exp.grid) {
        if (hasGrid) clearGrid();
        updatePeople(real || !exp ? [] : exp.hidden_people);
        onUpdate?.();
        return;
      }
      plane.visible = showExplore && hasGrid;
      if (exp.grid.rev !== gridRev) {
        gridRev = exp.grid.rev;
        fetchGrid(exp.grid);
      }
      updatePeople(exp.hidden_people);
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
