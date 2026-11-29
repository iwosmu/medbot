// The ways to the nearest AED, Stop the bleed kit and exit, alive (docs/drill.md, part 1).
//
// Each answer of /api/places/nearest (state.nearest) is a path on the floor in its sign's colour. One route on the map
// (docs/panel/CONTRACTS.md): while Cerber walks a plan, leads or searches, none of them draws (Cerber's own route is
// the one line). Idle, only the one the operator clicked (state.nearestShown) draws: strong, a pale lane with chevrons
// that flow toward the place at walking pace and a soft ring that pulses at its sign. Asked from a selected person
// tag, all three draw: the clicked one strong, the others thin. A new path draws
// itself from the person or the robot to the place; when the start moves, the path slides to its new shape.
// A label rides each path's middle: "AED · 23 m · about 20 s". A path over floor from the plan, not scanned
// ("guessed": true in the answer) is dashed and says so.
//
// During a fire drill (drill/) the drill's own plan for the way out takes the exit's place (state.drillRoute).
//
// Cost: the scene draws on demand. update() says when it wants its next picture: at once while a path draws
// or slides, every FLOW_MS while chevrons flow, never at rest. The flow rests after FLOW_REST_MS of the same
// path. The rings pulse in CSS (transform and opacity), which costs the scene no picture at all.
// prefers-reduced-motion: no drawing, no sliding, no flow, no pulse: the line and its label.

import { BufferAttribute, BufferGeometry, DoubleSide, GreaterDepth, Group, Mesh, ShaderMaterial } from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import { state, on, isReal } from "../../state.js";
import { NEAREST, labelOf } from "../../places.js";
import { LIFT, rgbOf, mix } from "../util.js";
import { WALK_MPS, between, busyFrom, easeInOut, easeOut, lengthOf, pathWords, pointAt, routeMode, simplify } from "./geom.js";
import { FX_STYLE } from "./style.js";

const DRAW_MS = 600;        // a new path draws itself in this long
const MORPH_MS = 450;       // and slides to a new shape in this long
const WEIGHT_MS = 220;      // thin to strong and back
const FLOW_MS = 24;         // with the wait for the next screen frame, chevrons move about 30 times a second: smooth at walking pace, half the cost of 60
const FLOW_REST_MS = 60000; // the same path for this long: the chevrons stop where they are (a click on its line again wakes them)
const STRONG_PX = 16, THIN_PX = 3.5;
const LINE_MIN_M = 0.03, LINE_MAX_M = 1.2;
const ROUND = 8;
const TONE = { aed: ["--place-route-aed", "#00804A"], bleed: ["--place-route-bleed", "#C8102E"], exit: ["--place-route-exit", "#1D1D1F"] };

const VERTEX = /* glsl */ `
  attribute vec2 edge;
  attribute float along;
  attribute float side;
  uniform float uPx;
  uniform float uScale;
  varying float vAlong;
  varying float vSide;
  varying float vHalf;
  void main() {
    vec4 eye = modelViewMatrix * vec4(position, 1.0);
    float half_m = clamp(0.5 * uPx * -eye.z / uScale, ${(LINE_MIN_M / 2).toFixed(3)}, ${(LINE_MAX_M / 2).toFixed(3)});
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position + vec3(edge.x, 0.0, edge.y) * half_m, 1.0);
    vAlong = along;
    vSide = side;
    vHalf = half_m;
  }`;

// One shader for both weights. uStrong 0: a plain line in the colour. 1: a pale lane, a fine core, and chevrons.
const FRAGMENT = /* glsl */ `
  uniform vec3 uColour;
  uniform vec3 uLane;
  uniform float uStrong;
  uniform float uDrawn;
  uniform float uPhase;     // metres the chevrons have moved
  uniform float uDash;
  uniform float uCorePx;
  uniform float uPx;
  varying float vAlong;
  varying float vSide;
  varying float vHalf;
  void main() {
    if (vAlong > uDrawn) discard;
    if (uDash > 0.5 && mod(vAlong, 1.0) > 0.62) discard;
    float s = abs(vSide);
    float aa = max(fwidth(vSide), 1e-4);
    vec3 c = uColour;
    if (uStrong > 0.001) {
      float core = 1.0 - smoothstep(uCorePx / uPx - aa, uCorePx / uPx + aa, s);
      float sp = max(0.35, 7.0 * vHalf);
      float ph = (vAlong + s * vHalf * 1.3 - uPhase) / sp;
      float f = fract(ph);
      float fw = max(fwidth(ph), 1e-4);
      float chevron = (smoothstep(0.0, fw, f) - smoothstep(0.16, 0.16 + fw, f)) * (1.0 - smoothstep(0.78 - aa, 0.78 + aa, s));
      vec3 lane = mix(uLane, uColour, max(core, chevron));
      c = mix(uColour, lane, uStrong);
    }
    gl_FragColor = vec4(c, 1.0);
  }`;

// A ribbon along the points, as marks.js's strip, with one more attribute: which side of the middle (-1 to 1).
function ribbon(points) {
  const position = [], edge = [], along = [], side = [], index = [];
  const put = (p, sx, sy, d, s) => {
    position.push(p[0], LIFT.path, -p[1]);
    edge.push(sx, -sy);
    along.push(d);
    side.push(s);
    return position.length / 3 - 1;
  };
  let d = 0, nx = 0, ny = 1;
  for (let i = 0; i < points.length; i++) {
    const p = points[i], q = points[i + 1];
    if (q) {
      const length = Math.hypot(q[0] - p[0], q[1] - p[1]);
      if (length > 1e-9) { nx = -(q[1] - p[1]) / length; ny = (q[0] - p[0]) / length; }
    }
    // A round cap at each corner: its side is read across the way that leaves the corner.
    const centre = put(p, 0, 0, d, 0);
    for (let k = 0; k <= ROUND; k++) {
      const a = (2 * Math.PI * k) / ROUND, cx = Math.cos(a), cy = Math.sin(a);
      const rim = put(p, cx, cy, d, cx * nx + cy * ny);
      if (k) index.push(centre, rim - 1, rim);
    }
    if (!q) break;
    const length = Math.hypot(q[0] - p[0], q[1] - p[1]);
    if (length < 1e-9) continue;
    const a = put(p, nx, ny, d, 1), b = put(p, -nx, -ny, d, -1);
    d += length;
    const c = put(q, nx, ny, d, 1), e = put(q, -nx, -ny, d, -1);
    index.push(a, b, c, b, e, c);
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(new Float32Array(position), 3));
  geometry.setAttribute("edge", new BufferAttribute(new Float32Array(edge), 2));
  geometry.setAttribute("along", new BufferAttribute(new Float32Array(along), 1));
  geometry.setAttribute("side", new BufferAttribute(new Float32Array(side), 1));
  geometry.setIndex(index);
  return geometry;
}

export function createPathFx({ placeLabels, requestRender }) {
  const object = new Group();
  const look = Object.assign(document.createElement("style"), { textContent: FX_STYLE });
  document.head.append(look);
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let reduced = motion.matches;
  const onMotion = () => { reduced = motion.matches; document.documentElement.toggleAttribute("data-fx-still", reduced); refresh(); };
  motion.addEventListener("change", onMotion);
  document.documentElement.toggleAttribute("data-fx-still", reduced);
  const stage = rgbOf("--stage", "#FAFAFA");

  const ones = NEAREST.map((n, i) => {
    const colour = rgbOf(...TONE[n.key]);
    const uniforms = (c) => ({
      uPx: { value: THIN_PX }, uScale: { value: 1000 }, uColour: { value: c }, uLane: { value: mix(c, stage, 0.86) },
      uStrong: { value: 0 }, uDrawn: { value: 1e9 }, uPhase: { value: 0 }, uDash: { value: 0 }, uCorePx: { value: 1.6 },
    });
    const material = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: uniforms(colour), side: DoubleSide });
    // Once more, pale, where a wall hides it: the operator still reads where the way goes.
    const hidden = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: uniforms(mix(colour, stage, 0.62)), side: DoubleSide, depthFunc: GreaterDepth, depthWrite: false });
    hidden.uniforms.uLane.value = mix(colour, stage, 0.9);
    const line = new Mesh(new BufferGeometry(), material), back = new Mesh(line.geometry, hidden);
    line.frustumCulled = back.frustumCulled = false;
    back.renderOrder = 1;
    const group = new Group();
    group.add(line, back);
    group.visible = false;
    object.add(group);

    const text = Object.assign(document.createElement("span"), { className: "fx-label__text" });
    const labelEl = Object.assign(document.createElement("div"), { className: "fx-label fx-label--" + n.key });
    labelEl.append(Object.assign(document.createElement("i"), { className: "fx-label__dot" }), text);
    const label = new CSS2DObject(labelEl);
    label.visible = false;
    const ringEl = Object.assign(document.createElement("div"), { className: "fx-ring fx-ring--" + n.key });
    const ring = new CSS2DObject(ringEl);
    ring.visible = false;
    object.add(label, ring);
    return {
      key: n.key, index: i, group, line, back, material, hidden, label, labelEl, text, ring, ringEl,
      target: null, shown: null, from: null, answer: null, length: 0,
      drawAt: -1, morphAt: -1, weightAt: -1, weightFrom: 0, weight: 0, strong: false, changedAt: 0, phase: 0, lastNow: 0, words: "",
    };
  });

  // What each line shows now: the drill's way out for the exit while a drill runs, else the server's answer.
  function answerOf(key) {
    if (key === "exit" && state.drillRoute) return state.drillRoute;
    const a = state.nearest && state.nearest[key];
    if (!a || !a.place || a.by !== "path" || !Array.isArray(a.path) || a.path.length < 2) return null;
    return a;
  }
  const kindWord = (key, a) => (key === "aed" ? "AED" : key === "bleed" ? "Stop the bleed kit" : labelOf(a.place ? a.place.kind : "exit"));

  function setGeometry(one, points) {
    one.line.geometry.dispose();
    one.line.geometry = one.back.geometry = ribbon(points);
    one.shown = points;
  }

  // Which lines draw now: "none", "picked" or "all" (geom.js routeMode).
  let mode = "picked";
  const modeNow = () => routeMode({ busy: busyFrom(state, isReal()), fromPerson: !!(state.nearest && state.nearest.from && state.nearest.from.person) });
  const drawn = (key) => (key === "exit" && !!state.drillRoute) || mode === "all" || (mode === "picked" && state.nearestShown === key);

  // The answers changed, or the selection, or the layer, or Cerber started or stopped: each line gets its target, and starts to draw or slide.
  function refresh() {
    const now = performance.now(), layerOn = state.layers.places !== false;
    mode = modeNow();
    for (const one of ones) {
      const a = layerOn && drawn(one.key) ? answerOf(one.key) : null;
      const points = a && a.path && a.path.length > 1 ? simplify(a.path) : null;
      const strong = !!points && (state.nearestShown === one.key || (one.key === "exit" && !!state.drillRoute));
      if (!points) {
        one.target = one.shown = one.from = one.answer = null;
        one.group.visible = one.label.visible = one.ring.visible = false;
        one.strong = false;
        one.weight = 0;
        continue;
      }
      const samePlace = one.answer && a.place && one.answer.place && one.answer.place.id === a.place.id;
      const changed = !one.target || points.length !== one.target.length || points.some((p, i) => p[0] !== one.target[i][0] || p[1] !== one.target[i][1]);
      if (changed) {
        if (!one.shown || reduced) {
          setGeometry(one, points);
          one.drawAt = reduced ? -1 : now;
          one.morphAt = -1;
        } else {
          one.from = one.shown;
          one.morphAt = now;
        }
        one.target = points;
        one.length = a.path_m ?? lengthOf(points);
        one.changedAt = now;
        if (!samePlace) one.ringEl.classList.remove("is-on");
      }
      one.answer = a;
      if (strong !== one.strong) {
        one.weightFrom = one.weight;
        one.weightAt = reduced ? -1 : now;
        if (reduced) one.weight = strong ? 1 : 0;
        one.strong = strong;
        if (strong) one.changedAt = now;
      }
      const words = pathWords(a.label || kindWord(one.key, a), one.length, { guessed: a.guessed === true, smoky: a.smoky === true, closed: a.closed === true });
      if (words !== one.words) { one.words = words; one.text.textContent = words; }
      one.labelEl.classList.toggle("is-strong", strong);
      one.labelEl.classList.toggle("is-warn", a.smoky === true || a.closed === true);
      one.material.uniforms.uDash.value = one.hidden.uniforms.uDash.value = a.guessed === true ? 1 : 0;
      one.group.visible = one.label.visible = true;
      one.ring.visible = strong && !!a.place;
      if (a.place) one.ring.position.set(a.place.x, 0, -a.place.y);
      one.ringEl.classList.toggle("is-on", strong && !reduced);
      one.group.position.y = strong ? 0.012 : 0.004 + one.index * 0.002; // the strong one over the others where they share a corridor
      one.line.renderOrder = strong ? 3 : 2;
    }
    placeLabels();
    requestRender();
  }

  // Labels apart: where two would sit on the same spot (paths that share a corridor), the later slides along.
  const SPOTS = [0.5, 0.64, 0.36, 0.76, 0.24];
  function placeLabelsOn() {
    const taken = [];
    for (const one of [...ones].sort((a, b) => b.strong - a.strong)) {
      if (!one.shown) continue;
      let at = pointAt(one.shown, 0.5);
      for (const t of SPOTS) {
        at = pointAt(one.shown, t);
        if (!taken.some((p) => Math.hypot(p[0] - at[0], p[1] - at[1]) < 2.2)) break;
      }
      taken.push(at);
      one.label.position.set(at[0], 0.05, -at[1]);
    }
  }

  // Before each picture. Returns how long until it wants the next one: 0 at once, a number of ms, -1 never.
  function update(camera, heightPx, ratio, now = performance.now()) {
    const scale = heightPx / (2 * Math.tan((camera.fov * Math.PI) / 360));
    let wait = -1;
    const soon = (ms) => { wait = wait < 0 ? ms : Math.min(wait, ms); };
    for (const one of ones) {
      if (!one.target) continue;
      // Slide from the old shape to the new.
      if (one.morphAt >= 0) {
        const k = (now - one.morphAt) / MORPH_MS;
        if (k >= 1) { setGeometry(one, one.target); one.morphAt = -1; one.from = null; }
        else { setGeometry(one, between(one.from, one.target, easeInOut(k))); soon(0); }
      }
      // Draw itself from the start to the place.
      let drawn = 1e9;
      if (one.drawAt >= 0) {
        const k = (now - one.drawAt) / DRAW_MS;
        if (k >= 1) one.drawAt = -1;
        else { drawn = easeOut(k) * lengthOf(one.shown) + 0.02; soon(0); }
      }
      // Thin to strong.
      if (one.weightAt >= 0) {
        const k = (now - one.weightAt) / WEIGHT_MS;
        one.weight = one.weightFrom + ((one.strong ? 1 : 0) - one.weightFrom) * easeOut(k);
        if (k >= 1) one.weightAt = -1;
        else soon(0);
      }
      // Chevrons toward the place, at walking pace. Their phase only grows while they flow, so a rest is a stand-still, not a jump.
      const flowing = one.strong && !reduced && now - one.changedAt < FLOW_REST_MS && one.weight > 0;
      if (flowing && one.lastNow) one.phase += (Math.min(now - one.lastNow, 100) / 1000) * WALK_MPS;
      one.lastNow = flowing ? now : 0;
      if (flowing) soon(FLOW_MS);
      const px = (THIN_PX + (STRONG_PX - THIN_PX) * one.weight) * ratio;
      for (const m of [one.material, one.hidden]) {
        const u = m.uniforms;
        u.uScale.value = scale;
        u.uPx.value = px;
        u.uCorePx.value = 1.6 * ratio;
        u.uStrong.value = one.weight;
        u.uDrawn.value = drawn;
        u.uPhase.value = one.phase;
      }
      one.label.visible = one.drawAt < 0 || now - one.drawAt > DRAW_MS * 0.5; // the label comes when the line is half drawn
    }
    placeLabelsOn();
    return wait;
  }

  // A click on the line again wakes a flow that rested.
  const wake = () => { for (const one of ones) if (one.strong) one.changedAt = performance.now(); requestRender(); };
  const off = [
    on("nearest", refresh),
    on("nearestShown", () => { refresh(); wake(); }),
    on("layers", refresh),
    on("placeKinds", refresh),
    on("drillRoute", refresh),
    // The state comes 10 times a second: the lines change only when Cerber starts or stops.
    on("twin", () => { if (modeNow() !== mode) refresh(); }),
    on("walk", () => { if (modeNow() !== mode) refresh(); }),
  ];
  refresh();

  return {
    object,
    update,
    // For browser checks: what each line shows.
    probe: () => ones.map((o) => ({ mode, key: o.key, shown: !!o.target, strong: o.strong, words: o.words, drawing: o.drawAt >= 0, morphing: o.morphAt >= 0, flowing: o.lastNow > 0 })),
    dispose() {
      off.forEach((stop) => stop());
      motion.removeEventListener("change", onMotion);
      for (const one of ones) { one.line.geometry.dispose(); one.material.dispose(); one.hidden.dispose(); one.labelEl.remove(); one.ringEl.remove(); }
      look.remove();
    },
  };
}
