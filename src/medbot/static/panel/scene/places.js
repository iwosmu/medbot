// The places in the scene (src/medbot/places.py): one sign for each, a DOM element put on its place by
// CSS2DRenderer as the pins are, so it keeps its size on the screen in the 3D view and in the top view.
// The name shows under the pointer and on the selected one. A click on a sign opens it in the menu.
//
// And the route to the nearest AED, Stop the bleed kit or way out whose line the operator clicked
// (state.nearestShown, state.nearest), as a dashed strip on the floor, by path on the map. A straight answer (no map to plan on) draws no line: it
// would cross walls.

import { Group, Mesh, ShaderMaterial, DoubleSide, GreaterDepth } from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import { state, on } from "../state.js";
import { selectPlace, groupOf, labelOf, NEAREST } from "../places.js";
import { sign } from "../../places-icons.js";
import { strip, VERTEX } from "./marks.js";
import { LIFT, rgbOf, mix } from "./util.js";

// The routes' dashes on the floor: 0.5 m of line, 0.3 m of gap.
const FRAGMENT = /* glsl */ `
  uniform vec3 uColour;
  varying float vAlong;
  void main() {
    if (mod(vAlong, 0.8) > 0.5) discard;
    gl_FragColor = vec4(uColour, 1.0);
  }`;
const ROUTE_TONE = { aed: ["--place-route-aed", "#00804A"], bleed: ["--place-route-bleed", "#C8102E"], exit: ["--place-route-exit", "#1D1D1F"] };

export function createPlaceSigns({ placeLabels, requestRender, drawRoutes = true }) { // drawRoutes false: scene/fx/paths.js draws them, alive
  const object = new Group();
  const signs = new Map(); // id -> { el, at, place }

  function make(place) {
    const el = document.createElement("div");
    el.className = "place";
    el.append(sign(place.kind, groupOf(place.kind)), Object.assign(document.createElement("span"), { className: "place__name" }));
    el.style.pointerEvents = "auto";
    el.addEventListener("click", () => {
      if (state.placeAdding) return; // the next click is a new place's: the floor under it, not this sign
      selectPlace(state.placeSelected === place.id ? null : place.id);
    });
    const one = { el, at: new CSS2DObject(el), place };
    object.add(one.at);
    return one;
  }

  // The end of the route that is shown: scene/declutter.js never lets this sign give way.
  const isTarget = (place) => {
    const shown = state.nearestShown && state.nearest && state.nearest[state.nearestShown];
    return !!(shown && shown.place && shown.place.id === place.id);
  };

  function show(one) {
    const { el, place } = one;
    el.dataset.id = place.id;
    el.dataset.kind = place.kind;
    el.classList.toggle("is-selected", place.id === state.placeSelected);
    el.classList.toggle("is-target", isTarget(place));
    const label = el.lastElementChild;
    const text = place.name + " · " + labelOf(place.kind);
    if (label.textContent !== text) label.textContent = text;
    el.setAttribute("aria-label", text);
    if (el.firstElementChild.dataset.kind !== place.kind) el.firstElementChild.replaceWith(sign(place.kind, groupOf(place.kind)));
    one.at.position.set(place.x, 0, -place.y);
    one.at.renderOrder = place.id === state.placeSelected ? 2 : 0;
  }

  function sync() {
    const live = new Set();
    for (const place of state.places) {
      live.add(place.id);
      let one = signs.get(place.id);
      if (!one) signs.set(place.id, (one = make(place)));
      one.place = place;
      show(one);
    }
    for (const [id, one] of signs) {
      if (live.has(id)) continue;
      object.remove(one.at);
      signs.delete(id);
    }
    placeLabels();
    requestRender();
  }

  // --- the routes ------------------------------------------------------------------------------
  const routes = new Group();
  const lines = NEAREST.map((n) => {
    const colour = rgbOf(...ROUTE_TONE[n.key]);
    const uniforms = (c) => ({ uPx: { value: 4 }, uScale: { value: 1000 }, uColour: { value: c } });
    const material = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: uniforms(colour), side: DoubleSide });
    // Once more, pale, where a wall hides it.
    const hidden = new ShaderMaterial({ vertexShader: VERTEX, fragmentShader: FRAGMENT, uniforms: uniforms(mix(colour, rgbOf("--stage", "#FAFAFA"), 0.65)), side: DoubleSide, depthFunc: GreaterDepth, depthWrite: false });
    const line = new Mesh(strip([]), material), back = new Mesh(line.geometry, hidden);
    line.frustumCulled = back.frustumCulled = false;
    back.renderOrder = 1;
    const group = new Group();
    group.position.y = 0.004; // a hair over the twin's path where the two meet
    group.add(line, back);
    group.visible = false;
    routes.add(group);
    return { key: n.key, group, line, back, material, hidden, points: null };
  });
  object.add(routes);

  function showRoutes() {
    const near = state.nearest, on_ = state.layers.places !== false;
    for (const one of signs.values()) one.el.classList.toggle("is-target", isTarget(one.place));
    for (const r of lines) {
      const a = near && near[r.key];
      const points = a && a.place && a.by === "path" && a.path && a.path.length > 1 ? a.path : null;
      r.group.visible = !!(drawRoutes && points && on_ && state.nearestShown === r.key);
      if (points && points !== r.points) {
        r.points = points;
        r.line.geometry.dispose();
        r.line.geometry = r.back.geometry = strip(points);
      }
    }
    requestRender();
  }

  function layer() {
    const on_ = state.layers.places !== false;
    document.documentElement.dataset.places = on_ ? "on" : "off";
    object.visible = on_;
    showRoutes();
    placeLabels();
  }

  const off = [
    on("places", sync),
    on("placeSelected", sync),
    on("placeKinds", sync),
    on("nearest", showRoutes),
    on("nearestShown", showRoutes),
    on("layers", layer),
  ];
  sync();
  layer();

  return {
    object,
    // Before each picture: the routes' width follows the drawing buffer, as the path's does.
    update(camera, heightPx, ratio) {
      const scale = heightPx / (2 * Math.tan((camera.fov * Math.PI) / 360));
      for (const r of lines) for (const m of [r.material, r.hidden]) { m.uniforms.uScale.value = scale; m.uniforms.uPx.value = 4 * ratio; }
    },
    dispose() {
      off.forEach((stop) => stop());
      for (const one of signs.values()) object.remove(one.at);
      signs.clear();
      for (const r of lines) { r.line.geometry.dispose(); r.material.dispose(); r.hidden.dispose(); }
    },
  };
}
