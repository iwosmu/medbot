// The fire drill in the scene (drill/, docs/drill.md). A SIMULATION, and marked so: a banner over the view.
//
//   smoke     a soft layer that hangs under the ceiling and thickens: the drill's smoke as a texture, drawn
//             three times at a little different heights with slow noise, so it reads as a volume in 3D and as
//             a grey tint from the top. Floor closed for people (thick smoke) is hatched under it.
//   fire      light, not flames: a warm glow on the walls and the floor near it (the clean model's own
//             light, model.setFire), a soft warm pool on the floor, a small hot core. It flickers while the drill plays.
//   heads     small dots under the ceiling (a made-up layout). An open head: a fine cone of drops, and a
//             wet sheen that spreads on the floor under it.
//   detectors small rings. A tripped one turns orange, with one ring that grows and fades (CSS).
//   alarm     a strobe at each fire alarm place, a slow red breath on the exit signs (CSS).
//
// Pictures: while the drill plays, about 30 a second (the same pace as the paths' flow). Paused: none. The
// strobes, rings and breath are CSS animations: they cost the scene no picture.

import {
  AdditiveBlending, BufferAttribute, BufferGeometry, CircleGeometry, Color, DataTexture, DoubleSide, Group, InstancedMesh, LinearFilter,
  Matrix4, Mesh, MeshBasicMaterial, NormalBlending, PlaneGeometry, Points, RGFormat, RingGeometry, ShaderMaterial, Sprite, SpriteMaterial,
  CanvasTexture, UnsignedByteType, Vector2,
} from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import { state, on } from "../../state.js";
import { CUT_M } from "../model.js";
import { DRILL_STYLE } from "./drill-style.js";

const PACE_MS = 24;            // while the drill plays: about 30 pictures a second
const LAYERS = [0, 0.09, 0.18];// the smoke's three sheets, metres over its base
const SHEET_ALPHA = [0.34, 0.24, 0.15]; // thinner as they go up: one soft volume, not three slabs
const DEVICE_UP = 0.34;        // the heads and detectors are on the ceiling: over the smoke's sheets, so they read through it
const WET_GROW_S = 25;         // a wet patch reaches its size in this long (drill time)
const SPRAY_R_M = 2.5;         // as drill/model.js: what one head wets
const DROPS = 420;             // drops in one head's cone
const CONE_M = 1.6;            // the cone's radius at the floor

const NOISE = /* glsl */ `
  float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p), u = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x), u.y);
  }
  float fbm(vec2 p) { float v = 0.0, a = 0.5; for (int i = 0; i < 4; i++) { v += a * noise(p); p = p * 2.03 + 17.1; a *= 0.5; } return v; }
`;
const FLAT_VERTEX = /* glsl */ `
  varying vec2 vUv;
  varying vec2 vWorld;
  void main() {
    vUv = uv;
    vec4 w = modelMatrix * vec4(position, 1.0);
    vWorld = vec2(w.x, -w.z);
    gl_Position = projectionMatrix * viewMatrix * w;
  }`;
const SMOKE_FRAGMENT = /* glsl */ `
  uniform sampler2D uTex;
  uniform float uTime;
  uniform float uSheet;
  uniform float uAlpha;
  uniform vec2 uTexel;
  varying vec2 vUv;
  varying vec2 vWorld;
  ${NOISE}
  void main() {
    // A small blur over the cells: the smoke's edge is soft, not the grid's step.
    vec4 tx = texture2D(uTex, vUv) * 0.36;
    vec2 o = uTexel * 1.25;
    tx += 0.16 * (texture2D(uTex, vUv + vec2(o.x, 0.0)) + texture2D(uTex, vUv - vec2(o.x, 0.0)) + texture2D(uTex, vUv + vec2(0.0, o.y)) + texture2D(uTex, vUv - vec2(0.0, o.y)));
    float d = tx.r, heat = tx.g;
    if (d < 0.004) discard;
    vec2 p = vWorld * 0.42 + vec2(uTime * 0.045, -uTime * 0.028) * (1.0 + uSheet * 0.6) + uSheet * 7.31;
    float n = fbm(p);
    float dens = d * (0.45 + 1.1 * n);
    // Its rim frays with the noise, so no sheet shows a straight edge.
    float rim = smoothstep(0.0, 0.22, d + (n - 0.5) * 0.16);
    float a = (1.0 - exp(-3.2 * dens)) * uAlpha * rim;
    vec3 light = vec3(0.47, 0.49, 0.52), dark = vec3(0.27, 0.28, 0.30);
    vec3 c = mix(light, dark, smoothstep(0.25, 1.0, d) * (0.6 + 0.4 * n));
    c = mix(c, vec3(0.50, 0.33, 0.22), clamp(heat * 1.6, 0.0, 0.5));
    gl_FragColor = vec4(c, a);
  }`;
// Floor closed for people: fine diagonal lines where the smoke is thick (byte 128: drill/model.js CLOSED_OD of OD_FULL).
const HATCH_FRAGMENT = /* glsl */ `
  uniform sampler2D uTex;
  uniform vec3 uColour;
  varying vec2 vUv;
  varying vec2 vWorld;
  void main() {
    float d = texture2D(uTex, vUv).r;
    float closed = smoothstep(0.47, 0.53, d);
    if (closed < 0.01) discard;
    float s = fract((vWorld.x + vWorld.y) / 0.5);
    float w = fwidth((vWorld.x + vWorld.y) / 0.5);
    float line = smoothstep(0.0, w, s) - smoothstep(0.05, 0.05 + w, s);
    gl_FragColor = vec4(uColour, 0.38 * closed * line);
  }`;
// A soft round pool: the fire's warmth on the floor, a wet patch.
const POOL_FRAGMENT = /* glsl */ `
  uniform vec3 uColour;
  uniform float uAlpha;
  uniform float uRim;
  uniform float uTime;
  varying vec2 vUv;
  varying vec2 vWorld;
  ${NOISE}
  void main() {
    vec2 q = vUv * 2.0 - 1.0;
    float r = length(q) + (noise(vWorld * 2.2) - 0.5) * 0.12 * uRim;
    if (r > 1.0) discard;
    float a = uAlpha * (1.0 - smoothstep(0.0, 1.0, r));
    a += uRim * uAlpha * 0.9 * (smoothstep(0.78, 0.94, r) - smoothstep(0.94, 1.0, r));
    gl_FragColor = vec4(uColour, a);
  }`;
const DROP_VERTEX = /* glsl */ `
  attribute vec3 head;      // where the head is, three's frame
  attribute vec4 seed;      // angle, spread, speed, phase
  uniform float uTime;
  uniform float uPx;
  varying float vFade;
  void main() {
    float u = fract(seed.w + uTime * (0.55 + 0.35 * seed.z));
    float r = ${CONE_M.toFixed(2)} * sqrt(seed.y) * u;
    vec3 p = head + vec3(cos(seed.x) * r, -head.y * u * u * 0.9 - head.y * u * 0.1, sin(seed.x) * r);
    vFade = (1.0 - u) * smoothstep(0.0, 0.08, u);
    vec4 eye = modelViewMatrix * vec4(p, 1.0);
    gl_Position = projectionMatrix * eye;
    gl_PointSize = uPx;
  }`;
const DROP_FRAGMENT = /* glsl */ `
  uniform vec3 uColour;
  varying float vFade;
  void main() {
    vec2 q = gl_PointCoord * 2.0 - 1.0;
    if (dot(q, q) > 1.0) discard;
    gl_FragColor = vec4(uColour, 0.75 * vFade);
  }`;

// The fire's core: a small soft disc, hot in its middle. Drawn once into a canvas.
function coreTexture() {
  const c = Object.assign(document.createElement("canvas"), { width: 128, height: 128 });
  const g = c.getContext("2d"), grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grad.addColorStop(0, "rgba(255,250,232,1)");
  grad.addColorStop(0.18, "rgba(255,214,140,0.95)");
  grad.addColorStop(0.42, "rgba(255,128,48,0.55)");
  grad.addColorStop(0.75, "rgba(214,64,24,0.14)");
  grad.addColorStop(1, "rgba(200,50,20,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  return new CanvasTexture(c);
}

export function createDrillFx({ placeLabels, requestRender, container, model }) {
  const object = new Group();
  object.visible = false;
  const look = Object.assign(document.createElement("style"), { textContent: DRILL_STYLE });
  document.head.append(look);
  const motion = matchMedia("(prefers-reduced-motion: reduce)");

  // --- the banner over the view: a simulation, always said ---------------------------------
  const banner = document.createElement("div");
  banner.className = "drill-banner";
  banner.setAttribute("role", "status");
  const bannerMark = Object.assign(document.createElement("span"), { className: "drill-banner__mark", textContent: "Simulation" });
  const bannerText = Object.assign(document.createElement("span"), { className: "drill-banner__text" });
  const bannerNote = Object.assign(document.createElement("span"), { className: "drill-banner__note", textContent: "made-up layout: this is not the building's fire plan" });
  banner.append(bannerMark, bannerText, bannerNote);
  banner.hidden = true;
  container.append(banner);
  // A narrow view gets the short banner: the mark and the time.
  const narrow = new ResizeObserver(([e]) => banner.classList.toggle("is-narrow", e.contentRect.width < 520));
  narrow.observe(container);

  // --- smoke ---------------------------------------------------------------------------------
  let tex = null, texBox = null, texData = null;
  const smokeUniforms = { uTex: { value: null }, uTime: { value: 0 }, uTexel: { value: new Vector2(1, 1) } };
  const sheets = LAYERS.map((_, i) => {
    const m = new ShaderMaterial({
      vertexShader: FLAT_VERTEX, fragmentShader: SMOKE_FRAGMENT, transparent: true, depthWrite: false, side: DoubleSide,
      uniforms: { uTex: smokeUniforms.uTex, uTime: smokeUniforms.uTime, uTexel: smokeUniforms.uTexel, uSheet: { value: i }, uAlpha: { value: SHEET_ALPHA[i] } },
    });
    const mesh = new Mesh(new PlaneGeometry(1, 1).rotateX(-Math.PI / 2), m);
    mesh.renderOrder = 10 + i;
    mesh.frustumCulled = false;
    object.add(mesh);
    return mesh;
  });
  const hatch = new Mesh(new PlaneGeometry(1, 1).rotateX(-Math.PI / 2), new ShaderMaterial({
    vertexShader: FLAT_VERTEX, fragmentShader: HATCH_FRAGMENT, transparent: true, depthWrite: false,
    uniforms: { uTex: smokeUniforms.uTex, uColour: { value: new Color(0.55, 0.18, 0.14) } },
  }));
  hatch.position.y = 0.02;
  hatch.renderOrder = 4;
  hatch.frustumCulled = false;
  object.add(hatch);

  function placeTexture(d) {
    const b = d.box, g = d.grid;
    if (!tex || tex.image.width !== b.w || tex.image.height !== b.h) {
      tex?.dispose();
      texData = new Uint8Array(b.w * b.h * 2);
      tex = new DataTexture(texData, b.w, b.h, RGFormat, UnsignedByteType);
      tex.magFilter = tex.minFilter = LinearFilter;
      tex.needsUpdate = true;
      smokeUniforms.uTex.value = tex;
      smokeUniforms.uTexel.value.set(1 / b.w, 1 / b.h);
    }
    texBox = b;
    const w = b.w * g.cell, h = b.h * g.cell, cx = g.x0 + (b.c0 + b.w / 2) * g.cell, cy = g.y0 + (b.r0 + b.h / 2) * g.cell;
    for (const m of [...sheets, hatch]) { m.scale.set(w, 1, h); m.position.x = cx; m.position.z = -cy; }
  }

  // --- the fire --------------------------------------------------------------------------------
  const pool = new Mesh(new PlaneGeometry(1, 1).rotateX(-Math.PI / 2), new ShaderMaterial({
    vertexShader: FLAT_VERTEX, fragmentShader: POOL_FRAGMENT, transparent: true, depthWrite: false,
    uniforms: { uColour: { value: new Color(1.0, 0.5, 0.18) }, uAlpha: { value: 0.0 }, uRim: { value: 0 }, uTime: { value: 0 } },
  }));
  pool.position.y = 0.025;
  pool.renderOrder = 5;
  const core = new Sprite(new SpriteMaterial({ map: coreTexture(), transparent: true, depthWrite: false, blending: NormalBlending }));
  core.renderOrder = 20;
  const halo = new Sprite(new SpriteMaterial({ map: core.material.map, transparent: true, depthWrite: false, blending: AdditiveBlending, opacity: 0.35 }));
  halo.renderOrder = 21;
  object.add(pool, core, halo);

  // --- heads, drops, wet floor; detectors ---------------------------------------------------------
  const dot = new CircleGeometry(0.07, 14).rotateX(-Math.PI / 2);
  const ringGeo = new RingGeometry(0.09, 0.14, 20).rotateX(-Math.PI / 2);
  const openDot = new CircleGeometry(0.1, 16).rotateX(-Math.PI / 2), tripDot = new CircleGeometry(0.13, 18).rotateX(-Math.PI / 2);
  const headsClosed = { mesh: null, material: new MeshBasicMaterial({ color: new Color(0.74, 0.76, 0.8), side: DoubleSide }) };
  const headsOpen = { mesh: null, material: new MeshBasicMaterial({ color: new Color(0.12, 0.47, 0.85), side: DoubleSide }) };
  const detIdle = { mesh: null, material: new MeshBasicMaterial({ color: new Color(0.6, 0.62, 0.66), side: DoubleSide }) };
  const detTripped = { mesh: null, material: new MeshBasicMaterial({ color: new Color(0.88, 0.47, 0), side: DoubleSide }) };
  const dropMaterial = new ShaderMaterial({
    vertexShader: DROP_VERTEX, fragmentShader: DROP_FRAGMENT, transparent: true, depthWrite: false,
    uniforms: { uTime: { value: 0 }, uPx: { value: 3 }, uColour: { value: new Color(0.1, 0.42, 0.8) } },
  });
  let drops = null;
  const wetMaterial = new ShaderMaterial({
    vertexShader: FLAT_VERTEX.replace("vec4 w = modelMatrix * vec4(position, 1.0);", "vec4 w = modelMatrix * instanceMatrix * vec4(position, 1.0);"),
    fragmentShader: POOL_FRAGMENT, transparent: true, depthWrite: false,
    uniforms: { uColour: { value: new Color(0.3, 0.55, 0.85) }, uAlpha: { value: 0.34 }, uRim: { value: 1 }, uTime: { value: 0 } },
  });
  let wet = null;
  const at = new Matrix4();

  function instanced(holder, geometry, points, y) {
    if (holder.mesh) { object.remove(holder.mesh); holder.mesh.dispose(); holder.mesh = null; }
    if (!points.length) return;
    const mesh = new InstancedMesh(geometry, holder.material, points.length);
    points.forEach((p, i) => { at.makeTranslation(p.x, y, -p.y); mesh.setMatrixAt(i, at); });
    mesh.instanceMatrix.needsUpdate = true;
    mesh.frustumCulled = false;
    mesh.renderOrder = 15;
    object.add(mesh);
    holder.mesh = mesh;
  }

  // --- the DOM over the scene: fire label, trip rings, strobes, closed exits --------------------------
  const doms = new Set();
  function dom(className, x, y, text) {
    const el = document.createElement("div");
    el.className = className;
    if (text != null) {
      const t = document.createElement("span");
      t.textContent = text;
      el.append(t);
    }
    const o = new CSS2DObject(el);
    o.position.set(x, 0, -y);
    object.add(o);
    doms.add(o);
    return o;
  }
  function dropDom(o) { if (!o) return; object.remove(o); o.element.remove(); doms.delete(o); }
  let fireLabel = null, extLabel = null;
  const strobes = [], exitMarks = new Map();

  // --- what the drill says ------------------------------------------------------------------------
  let d = null, shownOpen = "", shownTripped = "", playTime = 0, lastNow = 0, base = CUT_M + 0.12;
  const seenTrips = new Set();

  function onDrill() {
    const next = state.drill;
    const active = next.phase === "ready";
    document.documentElement.toggleAttribute("data-drill", next.phase !== "off" && next.phase !== "failed");
    banner.hidden = next.phase === "off" || next.phase === "failed";
    const short = banner.classList.contains("is-narrow");
    if (next.phase === "placing") bannerText.textContent = short ? "Fire drill" : "Fire drill · click the map where the fire starts";
    else if (next.phase === "working") bannerText.textContent = short ? "Fire drill" : "Fire drill · working it out";
    if (!active) {
      if (d) clear();
      d = null;
      object.visible = false;
      requestRender();
      return;
    }
    if (!d || d.fire !== next.fire) {
      clear();
      d = next;
      build();
    }
    d = next;
    const words = (short ? "" : "Fire drill · ") + mmss(next.t) + (short ? "" : " of " + mmss(next.duration) + " · " + next.speed + "×") + (next.playing ? "" : " · paused");
    if (bannerText.textContent !== words) bannerText.textContent = words;
    requestRender();
  }
  const mmss = (t) => Math.floor(t / 60) + ":" + String(Math.floor(t % 60)).padStart(2, "0");

  function build() {
    object.visible = true;
    placeTexture(d);
    instanced(headsClosed, dot, d.heads, base + DEVICE_UP);
    instanced(detIdle, ringGeo, d.detectors, base + DEVICE_UP);
    pool.position.x = core.position.x = halo.position.x = d.fire.x;
    pool.position.z = core.position.z = halo.position.z = -d.fire.y;
    fireLabel = dom("drill-fire", d.fire.x, d.fire.y, "Fire");
    for (const s of d.sounders) strobes.push(dom("drill-strobe", s.x, s.y));
    // The fire extinguisher nearest to the fire, in a straight line: where the operator would send someone first.
    let best = null;
    for (const e of d.extinguishers) { const m = Math.hypot(e.x - d.fire.x, e.y - d.fire.y); if (!best || m < best.m) best = { e, m }; }
    if (best) extLabel = dom("drill-ext", best.e.x, best.e.y, "Nearest extinguisher · " + Math.round(best.m) + " m from the fire");
    shownOpen = shownTripped = "";
    seenTrips.clear();
    playTime = 0;
  }

  function clear() {
    for (const o of [...doms]) dropDom(o);
    strobes.length = 0;
    exitMarks.clear();
    fireLabel = extLabel = null;
    for (const h of [headsClosed, headsOpen, detIdle, detTripped]) instanced(h, dot, [], 0);
    if (drops) { object.remove(drops); drops.geometry.dispose(); drops = null; }
    if (wet) { object.remove(wet); wet.dispose(); wet = null; }
    model?.setFire(0, 0, 0, 0);
    document.documentElement.removeAttribute("data-drill-alarm");
    shownOpen = shownTripped = "";
  }

  function onFrame(f) {
    if (!f || !d || !texData) return;
    const n = texBox.w * texBox.h;
    for (let i = 0; i < n; i++) { texData[2 * i] = f.smoke[i]; texData[2 * i + 1] = f.heat[i]; }
    tex.needsUpdate = true;
    // Heads that opened: their dots turn blue, drops fall, the floor gets wet.
    const openKey = f.open.join(",");
    if (openKey !== shownOpen) {
      shownOpen = openKey;
      const open = new Set(f.open);
      instanced(headsClosed, dot, d.heads.filter((h) => !open.has(h.id)), base + DEVICE_UP);
      const opened = d.heads.filter((h) => open.has(h.id));
      instanced(headsOpen, openDot, opened, base + DEVICE_UP + 0.002);
      buildDrops(opened);
      buildWet(opened);
    }
    const tripKey = f.tripped.join(",");
    if (tripKey !== shownTripped) {
      shownTripped = tripKey;
      const tripped = new Set(f.tripped);
      instanced(detIdle, ringGeo, d.detectors.filter((x) => !tripped.has(x.id)), base + DEVICE_UP);
      instanced(detTripped, tripDot, d.detectors.filter((x) => tripped.has(x.id)), base + DEVICE_UP + 0.002);
      // One ring for each detector that trips while the operator watches the drill play; none when scrubbed past.
      for (const x of d.detectors) {
        if (!tripped.has(x.id) || seenTrips.has(x.id)) continue;
        seenTrips.add(x.id);
        const trip = (d.trips || []).find((t) => t.id === x.id);
        if (!d.playing || !trip || f.time - trip.at > 3 * d.speed) continue;
        const ring = dom("drill-trip", x.x, x.y);
        setTimeout(() => dropDom(ring), 1600);
      }
      for (const id of seenTrips) if (!tripped.has(id)) seenTrips.delete(id);
    }
    document.documentElement.toggleAttribute("data-drill-alarm", !!f.alarm);
    for (const s of strobes) s.element.classList.toggle("is-on", !!f.alarm);
    // Exits whose way is in smoke: a small mark at the sign.
    const closed = new Set(f.route ? f.route.closedExits : []);
    for (const e of d.exits) {
      const has = exitMarks.get(e.id);
      if (closed.has(e.id) && !has) exitMarks.set(e.id, dom("drill-exit", e.x, e.y, "way in smoke"));
      else if (!closed.has(e.id) && has) { dropDom(has); exitMarks.delete(e.id); }
    }
    if (fireLabel) {
      const q = f.q, label = q < 5 ? "Fire · out" : "Fire · " + Math.round(q) + " kW";
      const span = fireLabel.element.firstElementChild;
      if (span.textContent !== label) span.textContent = label;
    }
    if (wet) updateWet(f.time);
    lastFrame = f;
    placeLabels();
    requestRender();
  }
  let lastFrame = null;

  function buildDrops(opened) {
    if (drops) { object.remove(drops); drops.geometry.dispose(); drops = null; }
    if (!opened.length || motion.matches) return;
    const head = new Float32Array(opened.length * DROPS * 3), seed = new Float32Array(opened.length * DROPS * 4), pos = new Float32Array(opened.length * DROPS * 3);
    let k = 0, rnd = 12345;
    const r = () => ((rnd = (rnd * 16807) % 2147483647) / 2147483647);
    for (const h of opened) for (let i = 0; i < DROPS; i++, k++) {
      head.set([h.x, base + DEVICE_UP, -h.y], 3 * k);
      seed.set([r() * Math.PI * 2, r(), r(), r()], 4 * k);
      pos.set([h.x, 0, -h.y], 3 * k);
    }
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(pos, 3));
    g.setAttribute("head", new BufferAttribute(head, 3));
    g.setAttribute("seed", new BufferAttribute(seed, 4));
    drops = new Points(g, dropMaterial);
    drops.frustumCulled = false;
    drops.renderOrder = 16;
    object.add(drops);
  }
  function buildWet(opened) {
    if (wet) { object.remove(wet); wet.dispose(); wet = null; }
    if (!opened.length) return;
    wet = new InstancedMesh(new PlaneGeometry(2 * SPRAY_R_M, 2 * SPRAY_R_M).rotateX(-Math.PI / 2), wetMaterial, opened.length);
    wet.userData.heads = opened.map((h) => ({ ...h, at: ((d.opens || []).find((o) => o.id === h.id) || { at: 0 }).at }));
    wet.frustumCulled = false;
    wet.renderOrder = 3;
    object.add(wet);
  }
  function updateWet(time) {
    wet.userData.heads.forEach((h, i) => {
      const k = Math.max(0.05, Math.sqrt(Math.min(1, Math.max(0, time - h.at) / WET_GROW_S)));
      at.makeScale(k, 1, k).setPosition(h.x, 0.015, -h.y);
      wet.setMatrixAt(i, at);
    });
    wet.instanceMatrix.needsUpdate = true;
  }

  function layer() {
    base = state.layers.ceiling ? 2.15 : CUT_M + 0.12;
    LAYERS.forEach((dy, i) => { sheets[i].position.y = base + dy; });
    if (d) { const f = lastFrame; shownOpen = shownTripped = ""; build_heights(); if (f) onFrame(f); }
    requestRender();
  }
  function build_heights() {
    instanced(headsClosed, dot, d.heads, base + DEVICE_UP);
    instanced(detIdle, ringGeo, d.detectors, base + DEVICE_UP);
  }

  // Before each picture.
  function update(camera, heightPx, ratio, now = performance.now()) {
    if (!d || !lastFrame) return -1;
    const playing = d.playing && !motion.matches;
    if (playing && lastNow) playTime += Math.min(100, now - lastNow) / 1000;
    lastNow = playing ? now : 0;
    smokeUniforms.uTime.value = playTime;
    dropMaterial.uniforms.uTime.value = playTime * 1.6;
    dropMaterial.uniforms.uPx.value = 2.6 * ratio;
    // The fire: brighter as it grows, a slow flicker while it plays.
    const q = lastFrame.q, size = q > 1 ? Math.pow(q, 0.4) : 0; // like a flame's height, Heskestad
    const flicker = playing ? 0.86 + 0.08 * Math.sin(playTime * 11.3) + 0.06 * Math.sin(playTime * 23.7 + 1.3) : 0.95;
    const glow = Math.min(1, size / 14) * flicker;
    core.scale.setScalar(0.25 + 0.06 * size * flicker);
    core.position.y = 0.15 + 0.012 * size;
    halo.scale.setScalar(0.6 + 0.16 * size * flicker);
    halo.position.y = 0.2 + 0.015 * size;
    core.visible = halo.visible = q > 1;
    pool.scale.set(1.5 + 0.4 * size, 1, 1.5 + 0.4 * size);
    pool.material.uniforms.uAlpha.value = 0.38 * glow;
    model?.setFire(d.fire.x, d.fire.y, 0.5, 1.4 * glow);
    return playing ? PACE_MS : -1;
  }

  const off = [on("drill", onDrill), on("drillFrame", onFrame), on("layers", layer)];
  layer();
  onDrill();

  return {
    object,
    update,
    probe: () => (d ? { phase: d.phase, t: d.t, open: lastFrame ? lastFrame.open.length : 0, tripped: lastFrame ? lastFrame.tripped.length : 0, alarm: lastFrame ? lastFrame.alarm : false } : null),
    dispose() {
      off.forEach((stop) => stop());
      clear();
      tex?.dispose();
      narrow.disconnect();
      banner.remove();
      look.remove();
    },
  };
}
