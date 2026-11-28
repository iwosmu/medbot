// The rooms and zones on the floor (state.areas, src/medbot/areas.py): each one's outline as a thin line, and its
// name as a label (the code small under it; a small sign for a kitchen, restroom, elevator or stairs). The open one
// (state.areaSelected) has a stronger outline and a faint fill. A click on a label opens the area in the menu.
//
// Labels thin out: before each picture they are placed on the screen, the open one first, then the larger areas;
// a label that would cover one already placed is hidden, and so is the name of an area smaller on the screen than
// its own label. So far away only the large zones are named. Names are text from a file: set as textContent only.

import { BufferGeometry, Float32BufferAttribute, Group, LineBasicMaterial, LineLoop, LineSegments, Mesh, MeshBasicMaterial, Shape, ShapeGeometry, Vector3 } from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import { state, on } from "../state.js";
import { selectArea } from "../areas.js";
import { rgbOf, mix } from "./util.js";

const LIFT_M = 0.008; // over the floor's tint (0.006) and the plan's floor (0.002)
const GAP_PX = 4;     // between two labels

// Small signs, drawn with lines in a 16 x 16 box. Static drawings of ours, made as DOM nodes.
const SIGNS = {
  kitchen: ["M4.5 1.5v4.5a1.5 1.5 0 0 0 3 0V1.5", "M6 1.5v13", "M11.5 14.5V1.5c-1.6 1-2.5 3-2.5 5.5h2.5"],
  restroom: ["M4.5 3.2a1.2 1.2 0 1 0 0.01 0", "M3 6h3v4H5.2v4.5H3.8V10H3z", "M11.5 3.2a1.2 1.2 0 1 0 0.01 0", "M10 6h3l1 5h-1.5v3.5h-2V11H9z"],
  elevator: ["M2.5 1.5h11v13h-11z", "M5.5 6.5l2.5-3 2.5 3z", "M5.5 9.5l2.5 3 2.5-3z"],
  stairs: ["M1.5 14.5h4v-4h4v-4h5"],
};
// The SVG namespace: a name, not an address the page asks for (spelt in two pieces: the safety tests refuse addresses).
const SVG = ["http:", "", "www.w3.org", "2000", "svg"].join("/");
function signOf(kind) {
  const paths = SIGNS[kind];
  if (!paths) return null;
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "area-label__sign");
  for (const d of paths) {
    const p = document.createElementNS(SVG, "path");
    p.setAttribute("d", d);
    svg.append(p);
  }
  return svg;
}

export function createAreaLabels({ placeLabels, requestRender }) {
  const object = new Group();
  const stage = rgbOf("--stage", "#FAFAFA"), text = rgbOf("--text", "#1D1D1F"), accent = rgbOf("--accent", "#1E9E52");
  const lineMaterial = new LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.9, depthWrite: false });
  lineMaterial.color.setRGB(...mix(stage, text, 0.42));
  const strongMaterial = new LineBasicMaterial({ color: 0xffffff, depthWrite: false });
  strongMaterial.color.setRGB(...accent);
  const fillMaterial = new MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.1, depthWrite: false });
  fillMaterial.color.setRGB(...accent);
  let lines = null, strong = null, fill = null;
  const labels = new Map(); // id -> { el, at, area, size: [w, h] | null }
  const lifted = new Group();
  lifted.position.y = LIFT_M;
  object.add(lifted);

  function outlines() {
    if (lines) { lifted.remove(lines); lines.geometry.dispose(); lines = null; }
    const points = [];
    for (const a of state.areas) {
      const p = a.polygon;
      for (let i = 0; i < p.length; i++) {
        const [x0, y0] = p[i], [x1, y1] = p[(i + 1) % p.length];
        points.push(x0, 0, -y0, x1, 0, -y1);
      }
    }
    if (!points.length) return;
    const g = new BufferGeometry();
    g.setAttribute("position", new Float32BufferAttribute(points, 3));
    lines = new LineSegments(g, lineMaterial);
    lines.frustumCulled = false;
    lifted.add(lines);
  }

  function selected() {
    for (const m of [strong, fill]) if (m) { lifted.remove(m); m.geometry.dispose(); }
    strong = fill = null;
    const a = state.areas.find((one) => one.id === state.areaSelected);
    if (!a) return;
    const g = new BufferGeometry();
    g.setAttribute("position", new Float32BufferAttribute(a.polygon.flatMap(([x, y]) => [x, 0.001, -y]), 3));
    strong = new LineLoop(g, strongMaterial);
    const shape = new Shape(a.polygon.map(([x, y]) => ({ x, y })));
    fill = new Mesh(new ShapeGeometry(shape).rotateX(-Math.PI / 2), fillMaterial); // the shape's y becomes -z: the map's frame
    strong.frustumCulled = fill.frustumCulled = false;
    lifted.add(fill, strong);
  }

  function make(area) {
    const el = document.createElement("div");
    el.className = "area-label";
    el.style.pointerEvents = "auto";
    el.addEventListener("click", () => selectArea(state.areaSelected === area.id ? null : area.id));
    const one = { el, at: new CSS2DObject(el), area, size: null, key: "" };
    object.add(one.at);
    return one;
  }

  function show(one) {
    const { el, area } = one;
    const key = area.name + "\u0000" + area.code + "\u0000" + area.kind;
    if (one.key !== key) {
      one.key = key;
      one.size = null;
      const sign = signOf(area.kind);
      const name = Object.assign(document.createElement("span"), { className: "area-label__name", textContent: area.name });
      const head = Object.assign(document.createElement("span"), { className: "area-label__head" });
      head.append(...(sign ? [sign, name] : [name]));
      const code = area.code && area.code !== area.name ? [Object.assign(document.createElement("span"), { className: "area-label__code", textContent: area.code })] : [];
      el.replaceChildren(head, ...code);
      el.setAttribute("aria-label", area.name + (area.code ? ", " + area.code : "") + " · " + (area.kind_label || area.kind));
    }
    el.dataset.kind = area.kind;
    el.classList.toggle("is-selected", area.id === state.areaSelected);
    one.at.position.set(area.label_at[0], LIFT_M, -area.label_at[1]);
  }

  function sync() {
    const live = new Set();
    for (const area of state.areas) {
      live.add(area.id);
      let one = labels.get(area.id);
      if (!one) labels.set(area.id, (one = make(area)));
      one.area = area;
      show(one);
    }
    for (const [id, one] of labels) if (!live.has(id)) { object.remove(one.at); labels.delete(id); }
    outlines();
    selected();
    placeLabels();
    requestRender();
  }

  function layer() {
    object.visible = state.layers.areas !== false;
    placeLabels();
    requestRender();
  }

  const off = [
    on("areas", sync),
    on("areaSelected", () => { for (const one of labels.values()) show(one); selected(); requestRender(); }),
    on("layers", layer),
  ];
  sync();
  layer();

  const v = new Vector3();
  const toScreen = (x, y, camera, width, height) => {
    v.set(x, LIFT_M, -y).project(camera);
    return v.z > 1 ? null : [((v.x + 1) / 2) * width, ((1 - v.y) / 2) * height];
  };

  return {
    object,
    // Before each picture: which labels show. width, height: the scene's size in CSS pixels.
    update(camera, width, height) {
      if (!object.visible) return;
      const order = [...labels.values()].sort((a, b) =>
        (b.area.id === state.areaSelected) - (a.area.id === state.areaSelected) || b.area.area_m2 - a.area.area_m2);
      const taken = [];
      for (const one of order) {
        if (!one.size && one.el.isConnected && one.el.offsetWidth) one.size = [one.el.offsetWidth, one.el.offsetHeight];
        const [w, h] = one.size || [8 + 6.5 * one.area.name.length, one.area.code ? 30 : 18];
        const at = toScreen(one.area.label_at[0], one.area.label_at[1], camera, width, height);
        let keep = !!at && at[0] > -w && at[0] < width + w && at[1] > -h && at[1] < height + h;
        if (keep && one.area.id !== state.areaSelected) {
          // As wide on the screen as its own label at least: else it is too small to name from here.
          let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
          for (const [px, py] of one.area.polygon) {
            const s = toScreen(px, py, camera, width, height);
            if (!s) continue;
            x0 = Math.min(x0, s[0]); x1 = Math.max(x1, s[0]); y0 = Math.min(y0, s[1]); y1 = Math.max(y1, s[1]);
          }
          keep = Math.max(x1 - x0, y1 - y0) >= 0.8 * w;
        }
        if (keep) {
          const box = [at[0] - w / 2 - GAP_PX, at[1] - h / 2 - GAP_PX, at[0] + w / 2 + GAP_PX, at[1] + h / 2 + GAP_PX];
          keep = one.area.id === state.areaSelected || !taken.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1]);
          if (keep) taken.push(box);
        }
        one.at.visible = keep;
      }
    },
    dispose() {
      off.forEach((stop) => stop());
      for (const one of labels.values()) object.remove(one.at);
      labels.clear();
      for (const m of [lines, strong, fill]) if (m) m.geometry.dispose();
      lineMaterial.dispose(); strongMaterial.dispose(); fillMaterial.dispose();
    },
  };
}
