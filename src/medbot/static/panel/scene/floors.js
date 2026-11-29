// The building's floors in the scene (state.floors, ../floors.js, docs/floors.md): the floor switch at the edge of
// the stage, and the Stack view, every floor one above the other with an exaggerated gap. The current floor is the
// scene itself, drawn full (`here`, the group that holds the map, the model, the tags and Cerber); each other floor
// is a quiet ghost plate: its floor and walls from its cells, and its name. A click on a plate, its name or the switch
// makes that floor current with a short glide: the plates slide, the current floor rides its own plate, the camera
// follows. With prefers-reduced-motion the glide is a cut.
//
// Without a floors file (or with one floor) none of this shows: no switch, no Stack button, no plate.
// Drawn on demand as the rest of the scene: update() says when it wants its next picture (0 while it glides, -1 at rest).

import { BufferGeometry, CanvasTexture, DoubleSide, Float32BufferAttribute, Group, LineBasicMaterial, LineLoop, LineSegments, Mesh, MeshBasicMaterial, PlaneGeometry, Raycaster, SRGBColorSpace, Vector2, Vector3 } from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import { state, on, isReal } from "../state.js";
import { frameOf, placeIn, intoFrame, between, gapFor, mapBox, boxIn, topDown, switchFloor } from "../floors.js";
import { bytesAt, clamp, mix, rgbOf } from "./util.js";

const GLIDE_MS = 820;   // a floor switch: the plates slide this long
const FADE_MS = 260;    // the plates come and go
const MAX_PX = 2048;    // a plate's picture is at most this many pixels a side
const STACK = { azimuth: -0.62, polar: 1.06 }; // the Stack view's angle: low enough to see the gaps
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);
const still = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

export function createFloorStack({ container, views, here, rig, requestRender, contentReady, contentBox = () => null, onSettle }) {
  const object = new Group();
  object.name = "floors";
  const el = (tag, className, props = {}) => Object.assign(document.createElement(tag), { className, ...props });

  // --- the switch and the Stack button ------------------------------------------------------------
  const bar = el("div", "scene-floors", { hidden: true });
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", "Floor");
  container.append(bar);
  const stackButton = el("button", "", { type: "button", textContent: "Stack", title: "All floors, one above the other", hidden: true });
  stackButton.setAttribute("aria-pressed", "false");
  stackButton.addEventListener("click", () => setStack(!stackOn));
  views.append(stackButton);

  // --- what is shown -------------------------------------------------------------------------------
  let stackOn = false;
  let focus = 0, ref = { x: 0, y: 0, yaw: 0 }, gap = 8; // the level at z = 0, the frame the scene is drawn in
  let glide = null;      // { from, to, fromRef, toRef, start, dur, toId }
  let alpha = 0, fade = null; // the plates' opacity, 0 to 1, and its change under way { from, to, start }
  const plates = new Map(); // id -> { floor, group, mesh, edge, label, material, seen: [x0, y0, x1, y1] | null }
  let listKey = "";

  const stage = rgbOf("--stage", "#FAFAFA"), ink = rgbOf("--text", "#1D1D1F"), accent = rgbOf("--accent", "#1E9E52");
  const edgeMaterial = new LineBasicMaterial({ transparent: true, depthWrite: false });
  edgeMaterial.color.setRGB(...mix(stage, ink, 0.38), SRGBColorSpace);
  const joinMaterial = new LineBasicMaterial({ transparent: true, depthWrite: false });
  joinMaterial.color.setRGB(...accent, SRGBColorSpace);
  const joins = new LineSegments(new BufferGeometry(), joinMaterial);
  joins.frustumCulled = false;
  object.add(joins);

  const floors = () => (state.floors ? state.floors.floors : []);
  const byId = (id) => floors().find((f) => f.id === id) || null;
  // The floor whose map the scene holds now: by the map's name (a switch changes the map a moment after it is asked).
  const contentFloor = () => (state.map ? floors().find((f) => f.map.name === state.map.name) || null : null);
  const several = () => floors().length > 1;

  // A floor's picture: its floor faint, its walls darker, what was not seen clear. Colours from the tokens.
  async function paint(p) {
    const f = p.floor, m = f.map;
    let cells;
    try {
      cells = new Uint8Array(await bytesAt(m.cells));
    } catch (e) {
      return console.error(e);
    }
    if (plates.get(f.id) !== p || cells.length !== m.width * m.height) return;
    const k = Math.max(1, Math.ceil(Math.max(m.width, m.height) / MAX_PX));
    const w = Math.ceil(m.width / k), h = Math.ceil(m.height / k);
    const canvas = Object.assign(document.createElement("canvas"), { width: w, height: h });
    const g = canvas.getContext("2d"), img = g.createImageData(w, h), px = img.data;
    const fill = mix(stage, ink, 0.1).map((v) => Math.round(v * 255)), wall = mix(stage, ink, 0.62).map((v) => Math.round(v * 255));
    let x0 = Infinity, y0 = Infinity, x1 = -1, y1 = -1;
    for (let r = 0; r < m.height; r++) {
      const row = r * m.width, pr = ((r / k) | 0) * w;
      for (let c = 0; c < m.width; c++) {
        const v = cells[row + c];
        if (!v) continue;
        const i = (pr + ((c / k) | 0)) * 4;
        if (v === 2) { px[i] = wall[0]; px[i + 1] = wall[1]; px[i + 2] = wall[2]; px[i + 3] = 235; }
        else if (px[i + 3] < 200) { px[i] = fill[0]; px[i + 1] = fill[1]; px[i + 2] = fill[2]; px[i + 3] = 120; }
        if (c < x0) x0 = c; if (c > x1) x1 = c; if (r < y0) y0 = r; if (r > y1) y1 = r;
      }
    }
    g.putImageData(img, 0, 0);
    const texture = new CanvasTexture(canvas);
    texture.colorSpace = SRGBColorSpace;
    p.material.map = texture;
    p.material.needsUpdate = true;
    p.mesh.visible = true;
    if (x1 >= 0) {
      const res = m.resolution, ox = m.origin[0], top = m.origin[1] + m.height * res;
      p.seen = [ox + x0 * res, top - (y1 + 1) * res, ox + (x1 + 1) * res, top - y0 * res];
      const [a, b, c, d] = p.seen;
      p.edge.geometry.dispose();
      p.edge.geometry = new BufferGeometry().setAttribute("position", new Float32BufferAttribute([a, 0, -b, c, 0, -b, c, 0, -d, a, 0, -d], 3));
    }
    requestRender();
  }

  function build() {
    const list = floors(), key = JSON.stringify(list.map((f) => [f.id, f.name, f.level, f.offset, f.map.name, f.map.width, f.map.height]));
    if (key === listKey) return;
    listKey = key;
    for (const p of plates.values()) {
      object.remove(p.group, p.label);
      p.mesh.geometry.dispose();
      p.material.map?.dispose();
      p.material.dispose();
      p.edge.geometry.dispose();
      p.label.element.remove();
    }
    plates.clear();
    if (list.length < 2) return;
    for (const f of list) {
      const m = f.map, W = m.width * m.resolution, H = m.height * m.resolution;
      const geometry = new PlaneGeometry(W, H);
      geometry.rotateX(-Math.PI / 2);
      geometry.translate(m.origin[0] + W / 2, 0, -(m.origin[1] + H / 2));
      const material = new MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false, side: DoubleSide });
      const mesh = new Mesh(geometry, material);
      mesh.visible = false; // until its picture came
      mesh.userData.floor = f.id;
      const [a, b, c, d] = mapBox(f);
      const edge = new LineLoop(new BufferGeometry().setAttribute("position", new Float32BufferAttribute([a, 0, -b, c, 0, -b, c, 0, -d, a, 0, -d], 3)), edgeMaterial);
      const group = new Group();
      group.add(mesh, edge);
      const button = el("button", "floor-plate", { type: "button" });
      button.append(el("span", "floor-plate__name", { textContent: f.name }), el("span", "floor-plate__note"));
      button.addEventListener("click", () => switchFloor(f.id));
      button.addEventListener("pointerdown", (e) => e.stopPropagation());
      const label = new CSS2DObject(button);
      label.center.set(0, 1.2);
      const p = { floor: f, group, mesh, edge, label, material, seen: null };
      plates.set(f.id, p);
      object.add(group, label);
      paint(p);
    }
    let span = 0;
    for (const f of list) { const b = boxIn(frameOf(list[0]), f, mapBox(f)); span = Math.max(span, b[2] - b[0], b[3] - b[1]); }
    gap = gapFor(span);
  }

  // The floors as the switch shows them: the top level first.
  let barKey = "";
  function showBar() {
    const f = state.floors, list = f ? topDown(f.floors) : [];
    const blocked = !f ? "" : isReal() ? "the panel shows the real robot" : f.switch.allowed ? "" : f.switch.why || "medbot does not switch floors now";
    const key = JSON.stringify([list.map((x) => [x.id, x.name]), f && f.current, blocked, glide && glide.toId]);
    if (key === barKey) return;
    barKey = key;
    bar.hidden = list.length < 2;
    stackButton.hidden = list.length < 2 || !contentFloor();
    bar.replaceChildren();
    const shown = glide ? glide.toId : f && f.current;
    for (const x of list) {
      const b = el("button", "", { type: "button", textContent: x.name });
      b.setAttribute("aria-pressed", String(x.id === shown));
      b.title = blocked ? "The floor stays: " + blocked : x.id === shown ? x.name + ": shown" : "Show " + x.name;
      if (blocked && x.id !== shown) b.setAttribute("aria-disabled", "true");
      b.addEventListener("click", () => switchFloor(x.id));
      bar.append(b);
    }
    if (!stackButton.hidden) stackButton.setAttribute("aria-pressed", String(stackOn));
    else if (stackOn) setStack(false);
  }

  // Rest: the current floor at z = 0 in its own frame.
  function rest() {
    const c = byId(state.floors && state.floors.current) || contentFloor();
    if (!c || glide) return;
    focus = c.level;
    ref = frameOf(c);
  }

  // The view's box with every plate, at the end of a glide under way: what the camera frames in the Stack view.
  // extra: a box [x0, y0, x1, y1] of the current floor in its own frame (its plan's floor, say), kept in the picture too.
  function box(extra = null) {
    const toRef = glide ? glide.toRef : ref, toFocus = glide ? glide.to : focus;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, lo = 0, hi = 0;
    for (const p of plates.values()) {
      const b = boxIn(toRef, p.floor, p.seen || mapBox(p.floor)), z = (p.floor.level - toFocus) * gap;
      x0 = Math.min(x0, b[0]); y0 = Math.min(y0, b[1]); x1 = Math.max(x1, b[2]); y1 = Math.max(y1, b[3]);
      lo = Math.min(lo, z); hi = Math.max(hi, z);
    }
    const content = contentFloor();
    if (extra && content) {
      const b = boxIn(toRef, content, extra);
      x0 = Math.min(x0, b[0]); y0 = Math.min(y0, b[1]); x1 = Math.max(x1, b[2]); y1 = Math.max(y1, b[3]);
    }
    if (!Number.isFinite(x0)) return null;
    return { x0, y0, x1, y1, bottom: lo, top: hi + 2.4 };
  }

  function setStack(on_) {
    if (on_ && (!several() || !contentFloor())) on_ = false;
    if (on_ === stackOn) return;
    stackOn = on_;
    stackButton.setAttribute("aria-pressed", String(stackOn));
    fadeTo(stackOn ? 1 : 0);
    if (stackOn) { const b = box(contentBox()); if (b) rig.frame(b, STACK, still()); }
    else onSettle(true);
    requestRender();
  }

  function fadeTo(to) {
    if (still()) { alpha = to; fade = null; return; }
    fade = { from: alpha, to, start: performance.now() };
  }

  function startGlide(toId) {
    const to = byId(toId), from = contentFloor() || byId(state.floors && state.floors.current);
    if (!to || !from) return;
    glide = { from: focus, to: to.level, fromRef: { ...ref }, toRef: frameOf(to), start: performance.now(), dur: still() ? 0 : GLIDE_MS, toId };
    if (!stackOn) fadeTo(1);
    if (stackOn) { const b = box(); if (b) rig.frame(b, null, still()); }
    showBar();
    requestRender();
  }

  // Each picture: where each plate is, where the current floor's group is. Returns when the next picture is wanted.
  function update(camera, _h, _ratio, now) {
    let wait = -1;
    if (glide) {
      const t = glide.dur ? clamp((now - glide.start) / glide.dur, 0, 1) : 1, k = ease(t);
      focus = glide.from + (glide.to - glide.from) * k;
      ref = between(glide.fromRef, glide.toRef, k);
      if (t >= 1) {
        glide = null;
        if (!stackOn) fadeTo(0);
        rest();
        showBar();
        onSettle(!stackOn);
      } else wait = 0;
    }
    if (fade) {
      const t = clamp((now - fade.start) / FADE_MS, 0, 1);
      alpha = fade.from + (fade.to - fade.from) * t;
      if (t >= 1) fade = null;
      else wait = 0;
    }
    const content = contentFloor(), showing = alpha > 0.001 && plates.size > 1;
    const ready = content && contentReady();
    for (const p of plates.values()) {
      const pose = placeIn(ref, p.floor), z = (p.floor.level - focus) * gap;
      const isContent = content && p.floor.id === content.id;
      p.group.position.set(pose.x, z, -pose.y);
      p.group.rotation.y = pose.yaw;
      p.group.visible = showing && !(isContent && ready);
      p.material.opacity = alpha * (isContent ? 0.9 : 0.8);
      edgeMaterial.opacity = alpha * 0.7;
      // The name at the plate's corner farthest left on the screen: the names of the floors stand one above the other.
      const b = p.seen || mapBox(p.floor), c = Math.cos(pose.yaw), s = Math.sin(pose.yaw);
      let left = Infinity;
      for (const x of [b[0], b[2]]) for (const y of [b[1], b[3]]) {
        corner.set(pose.x + c * x - s * y, z, -(pose.y + s * x + c * y));
        const sx = corner.clone().project(camera).x;
        if (sx < left) { left = sx; p.label.position.copy(corner); }
      }
      p.label.visible = showing;
      const current = state.floors && p.floor.id === (glide ? glide.toId : state.floors.current);
      p.label.element.classList.toggle("is-current", !!current);
      p.label.element.style.opacity = String(alpha);
      p.label.element.lastChild.textContent = current ? "shown" : "";
      p.label.element.setAttribute("aria-label", p.floor.name + (current ? ", shown" : ": show this floor"));
    }
    // The current floor rides its plate (still at z = 0 at rest, in its own frame).
    if (content && plates.size > 1) {
      const pose = placeIn(ref, content);
      here.position.set(pose.x, (content.level - focus) * gap, -pose.y);
      here.rotation.y = pose.yaw;
    } else {
      here.position.set(0, 0, 0);
      here.rotation.y = 0;
    }
    // Stairs and elevators near the same x, y on two levels: thin lines between them.
    const points = [];
    if (showing && state.floors) {
      for (const j of state.floors.joins || []) {
        const fa = byId(j.a.floor), fb = byId(j.b.floor);
        if (!fa || !fb) continue;
        const a = intoFrame(ref, j.a.x, j.a.y), b = intoFrame(ref, j.b.x, j.b.y);
        points.push(a.x, (fa.level - focus) * gap, -a.y, b.x, (fb.level - focus) * gap, -b.y);
      }
    }
    joins.geometry.dispose();
    joins.geometry = new BufferGeometry().setAttribute("position", new Float32BufferAttribute(points, 3));
    joins.visible = points.length > 0;
    joinMaterial.opacity = 0.85 * alpha;
    return wait;
  }

  // Which plate is under this point of the screen, or null. Only while the plates show.
  const caster = new Raycaster(), ndc = new Vector2();
  const corner = new Vector3();
  function pick(clientX, clientY, camera) {
    if (alpha < 0.5 || plates.size < 2) return null;
    const r = container.getBoundingClientRect();
    ndc.set(((clientX - r.left) / r.width) * 2 - 1, 1 - ((clientY - r.top) / r.height) * 2);
    caster.setFromCamera(ndc, camera);
    const meshes = [...plates.values()].filter((p) => p.group.visible && p.mesh.visible).map((p) => p.mesh);
    const hit = caster.intersectObjects(meshes, false)[0];
    return hit ? hit.object.userData.floor : null;
  }

  const off = [
    on("floors", () => { build(); rest(); showBar(); requestRender(); }),
    on("map", () => { showBar(); requestRender(); }),
    on("odom", showBar),
    on("walk", showBar),
    on("floor-switch", ({ to }) => startGlide(to)),
    on("floor-switch-failed", ({ from }) => { if (from) startGlide(from); }),
  ];
  if (state.floors) { build(); rest(); showBar(); }

  return {
    object,
    update,
    pick,
    box,
    get on() { return stackOn; },
    // The scene keeps its camera through a new map while the stack shows or a switch glides.
    holdsCamera: () => stackOn || !!glide,
    dispose() {
      off.forEach((stop) => stop());
      for (const p of plates.values()) p.label.element.remove();
      bar.remove();
      stackButton.remove();
    },
  };
}
