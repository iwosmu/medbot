// The layers: what the scene draws. Seven switches; each is `api.setLayer`.

import { state, on } from "../state.js";
import * as api from "../api.js";
import { h } from "./dom.js";

// In this order, with these words. A layer `state` has and this list does not is shown under its own name.
const NAMES = { cloud: "Point cloud", ceiling: "Ceiling", walkable: "Walkable area", explore: "Exploration map", hiddenPeople: "Hidden people", path: "Path", labels: "Labels", color: "Colour", places: "Places" };

export function createLayers() {
  const grid = h("div", { class: "switches" });
  const none = h("p", { class: "empty", text: "This map has no point cloud: the walls are drawn as blocks.", hidden: true });
  const switches = new Map();

  function show() {
    const names = [...Object.keys(NAMES).filter((n) => n in state.layers), ...Object.keys(state.layers).filter((n) => !(n in NAMES))];
    for (const name of names) {
      if (!switches.has(name)) {
        const one = h("button", { class: "switch", type: "button", role: "switch", onclick: () => api.setLayer(name, !state.layers[name]) },
          h("span", { text: NAMES[name] || name }), h("i"));
        switches.set(name, one);
        grid.append(one);
      }
      switches.get(name).setAttribute("aria-checked", String(!!state.layers[name]));
    }
    // The pins are the menu's to style, so their labels are hidden here: panel.css reads this off the page's root.
    document.documentElement.dataset.labels = state.layers.labels === false ? "off" : "on";
    none.hidden = !state.map || !!state.cloud || !!(state.map.scanAssets?.model || state.map.scanAssets?.mesh);
    if (state.map?.scanAssets) {
      for (const [key, button] of switches) {
        button.hidden = !["cloud", "ceiling", "walkable", "path"].includes(key);
      }
      switches.get("cloud").firstChild.textContent = "Building model";
    }
  }
  on("layers", show);
  on("cloud", show);
  on("map", show);
  show();

  return h("section", { class: "sec layers" }, h("div", { class: "sec__head" }, h("h2", { text: "Layers" })), grid, none);
}
